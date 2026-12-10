<?php
declare(strict_types=1);

/* ============================================================
 * ECPC 2026-style Standings Page
 * - Reads all *.html group files in $GROUPS_DIR (group name = filename)
 * - "All groups" merges all teams from every *.html file
 * - Filters solves by $elapsedMinutes and freezes at $FREEZE_MINUTES
 * ============================================================ */

// ---------- Configuration ----------
$GROUPS_DIR         = __DIR__;              // folder containing official.html, Unofficial.html, etc.
$IGNORE_HTML_FILES  = ['index.html', 'full.html', 'fullnums.html', 'summary.html', 'sumatt.html', 'sumtime.html', 'pc2export.html', 'all.html', 'standings.html', 'out.html', 'iscoreboard.php.html'];
$CONTEST_START_TIME    = null;                 // e.g. '2026-12-09 20:00:00' (fallback if HTML has no data-elapsed)
$CONTEST_DURATION_MINUTES = 300;             // 5 hours (used if HTML has no data-remaining)
$FREEZE_MINUTES        = 240;                // freeze at minute 240 (4:00:00); set null to disable freeze
$UNFREEZE           = false;                // set true to reveal frozen solves
$UNOFFICIAL_GROUPS  = ['Unofficial', 'Virtual']; // excluded in "Official summary"
$CONTEST_TITLE      = null;                 // null = use title from first HTML file
$LOGO_LEFT          = 'logo.png';
$LOGO_RIGHT         = 'acpclogo.png';
$REFRESH_SECONDS    = 60;
$PENALTY_PER_WRONG  = 20;

$PROBLEM_COLORS = [
    'A' => ['#ffa500', 'Orange'],       'B' => ['#000000', 'Black'],
    'C' => ['#ffffff', 'White'],        'D' => ['#00ff00', 'Green'],
    'E' => ['#ffff00', 'Yellow'],       'F' => ['#fffe7a', 'Light Yellow'],
    'G' => ['#76ff7b', 'Light Green'],  'H' => ['#a87900', 'Bronze'],
    'I' => ['#800080', 'Purple'],       'J' => ['#0000ff', 'Blue'],
    'K' => ['#808080', 'Gray'],         'L' => ['#ff0000', 'Red'],
    'M' => ['#ffd700', 'Gold'],         'N' => ['#ffc0cb', 'Pink'],
    'O' => ['#add8e6', 'Light Blue'],
];

// ---------- Helpers ----------
function h(string $s): string { return htmlspecialchars($s, ENT_QUOTES, 'UTF-8'); }

function parseElapsedSeconds(?string $e): ?int {
    if ($e === null || trim($e) === '') return null;
    $p = explode(':', trim($e));
    if (count($p) === 3 && is_numeric($p[0]) && is_numeric($p[1]) && is_numeric($p[2])) {
        return ((int)$p[0]) * 3600 + ((int)$p[1]) * 60 + (int)$p[2];
    }
    if (count($p) === 2 && is_numeric($p[0]) && is_numeric($p[1])) {
        return ((int)$p[0]) * 60 + (int)$p[1];
    }
    return null;
}

function resolveElapsedSeconds(?string $start, ?string $htmlElapsed): ?int {
    $sec = parseElapsedSeconds($htmlElapsed);
    if ($sec !== null) return max(0, $sec);
    if ($start === null || trim($start) === '') return null;
    $ts = strtotime($start);
    return $ts === false ? null : max(0, time() - $ts);
}

function readWithRetry(string $path, int $retries = 5): ?string {
    if (!is_file($path)) return null;
    for ($i = 0; $i < $retries; $i++) {
        $raw = @file_get_contents($path);
        if ($raw !== false && trim($raw) !== '') {
            return (string)preg_replace('/^\xEF\xBB\xBF/', '', $raw);
        }
        usleep(60000);
    }
    return null;
}

/** Parse PC^2 cell text into [accepted, wrong, time, pending]. */
function parseCell(string $text, string $classAttr = ''): array {
    $t = trim(str_replace("\xc2\xa0", ' ', (string)preg_replace('/\s+/', ' ', $text)));
    $isPendingClass = str_contains($classAttr, 'pending');
    if ($t === '' || $t === '.' || $t === '--' || $t === '0/--') return [false, 0, 0, false];
    if (preg_match('/^(\d+)\s*\/\s*(\d+)$/', $t, $m))               return [true, max(0, (int)$m[1] - 1), (int)$m[2], false];
    if (preg_match('/^(\d+)\s*\/\s*--$/', $t, $m))                  return [false, (int)$m[1], 0, $isPendingClass];
    if (preg_match('/^\+(\d+)m(?:\s*\(-(\d+)\))?$/', $t, $m))        return [true, isset($m[2]) ? (int)$m[2] : 0, (int)$m[1], false];
    if (preg_match('/^\?(\d+)$/', $t, $m))                          return [false, (int)$m[1], 0, true];
    if (preg_match('/^-(\d+)$/', $t, $m))                           return [false, (int)$m[1], 0, $isPendingClass];
    return [false, 0, 0, false];
}

function extractOrgFromName(string $teamName): string {
    return preg_match('/\(([^()]+)\)\s*$/', $teamName, $m) ? trim($m[1]) : '';
}

function textColorFor(string $hex): string {
    $hex = ltrim($hex, '#');
    if (strlen($hex) !== 6) return '#333333';
    $r = hexdec(substr($hex, 0, 2)); $g = hexdec(substr($hex, 2, 2)); $b = hexdec(substr($hex, 4, 2));
    return (0.299 * $r + 0.587 * $g + 0.114 * $b) < 128 ? '#ffffff' : '#333333';
}

function avatarDataUri(string $label, bool $isUnofficial): string {
    $clean = trim((string)preg_replace('/\s*\([^)]*\)\s*$/', '', $label));
    $initials = strtoupper(mb_substr($clean !== '' ? $clean : 'T', 0, 2));
    $bg = $isUnofficial ? '#34495e' : '#2c3e50';
    $svg = '<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96">'
         . '<rect width="96" height="96" rx="18" fill="' . $bg . '"/>'
         . '<text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle" fill="#ffffff" '
         . 'font-family="Segoe UI,Arial,sans-serif" font-size="34" font-weight="700">'
         . htmlspecialchars($initials, ENT_XML1, 'UTF-8') . '</text></svg>';
    return 'data:image/svg+xml;utf8,' . rawurlencode($svg);
}

/** Parse one PC^2-format HTML file into metadata + raw team rows. */
function parseGroupHtml(string $filePath, string $groupName): array {
    $raw = readWithRetry($filePath);
    if ($raw === null) return ['title' => null, 'elapsed' => '', 'updated' => '', 'problems' => [], 'rows' => []];

    libxml_use_internal_errors(true);
    $dom = new DOMDocument();
    $dom->loadHTML('<?xml encoding="UTF-8">' . $raw);
    libxml_clear_errors();
    $xp = new DOMXPath($dom);

    $title = null;
    if ($n = $xp->query('//h2 | //h1')->item(0)) {
        $t = trim($n->textContent);
        if ($t !== '') $title = (string)preg_replace('/^Summary\s*-\s*/i', '', $t);
    }
    $body = $xp->query('//body')->item(0);
    $htmlElapsed = ($body instanceof DOMElement) ? $body->getAttribute('data-elapsed') : '';
    $htmlElapsedSecs = ($body instanceof DOMElement) ? $body->getAttribute('data-elapsed-secs') : '';
    if ($htmlElapsedSecs !== '' && is_numeric($htmlElapsedSecs)) {
        $sec = (int)$htmlElapsedSecs;
        $htmlElapsed = sprintf('%d:%02d:%02d', intdiv($sec, 3600), intdiv($sec % 3600, 60), $sec % 60);
    }
    if ($htmlElapsed === '' && ($timerNode = $xp->query('//*[contains(@class, "timer-display")]')->item(0))) {
        $htmlElapsed = trim($timerNode->textContent);
    }
    $htmlRemaining = ($body instanceof DOMElement) ? $body->getAttribute('data-remaining') : '';
    $htmlRemainingSecs = ($body instanceof DOMElement) ? $body->getAttribute('data-remaining-secs') : '';
    if ($htmlRemainingSecs !== '' && is_numeric($htmlRemainingSecs)) {
        $rsec = (int)$htmlRemainingSecs;
        $htmlRemaining = sprintf('%d:%02d:%02d', intdiv($rsec, 3600), intdiv($rsec % 3600, 60), $rsec % 60);
    }
    $htmlFrozen    = ($body instanceof DOMElement) ? strtolower($body->getAttribute('data-frozen')) : '';
    $htmlStopped   = ($body instanceof DOMElement) ? strtolower($body->getAttribute('data-stopped')) : '';
    $htmlUpdated   = ($body instanceof DOMElement) ? $body->getAttribute('data-updated') : '';
    if ($htmlUpdated === '' && preg_match('/Last updated[:\s]+([^\r\n<]+)/i', $raw, $um)) {
        $htmlUpdated = trim($um[1]);
    }

    $problems = [];
    $rows     = [];
    $table    = $xp->query('//table')->item(0);
    if ($table) {
        foreach ($xp->query('.//tr', $table) as $tr) {
            $ths = $xp->query('./th', $tr);
            if ($ths->length >= 5 && !$problems) {
                $firstHdr = strtolower(trim($ths->item(0)->textContent));
                $startCol = $firstHdr === 'photo' ? 5 : 4;
                $last     = strtolower(trim($ths->item($ths->length - 1)->textContent));
                $limit    = (str_contains($last, 'total') || str_contains($last, 'att')) ? $ths->length - 1 : $ths->length;
                for ($i = $startCol; $i < $limit; $i++) {
                    $label = trim($ths->item($i)->textContent);
                    $idx   = count($problems);
                    $problems[] = ['letter' => chr(65 + $idx), 'title' => $label !== '' ? $label : chr(65 + $idx)];
                }
                continue;
            }

            $tds = $xp->query('./td', $tr);
            if (!$problems || $tds->length < 4 + count($problems)) continue;

            $hasPhotoCol = $tds->length >= 5 + count($problems) && $xp->query('.//img', $tds->item(0))->length > 0;
            $offset      = $hasPhotoCol ? 1 : 0;

            $team = trim($tds->item($offset + 1)->textContent);
            if ($team === '' || stripos($team, 'Submitted/1st') !== false || stripos($team, 'Submitted /') !== false) continue;

            $rowOrg = ($tr instanceof DOMElement && $tr->getAttribute('data-organization') !== '')
                ? $tr->getAttribute('data-organization')
                : extractOrgFromName($team);
            $photoSrc = '';
            if ($hasPhotoCol && ($img = $xp->query('.//img', $tds->item(0))->item(0)) instanceof DOMElement) {
                $photoSrc = $img->getAttribute('src');
            }

            $cells = [];
            foreach ($problems as $i => $_) {
                $tdNode  = $tds->item($offset + 4 + $i);
                $clsAttr = ($tdNode instanceof DOMElement) ? $tdNode->getAttribute('class') : '';
                $cells[] = parseCell($tdNode ? $tdNode->textContent : '', $clsAttr);
            }

            $rows[] = [
                'team'     => $team,
                'org'      => $rowOrg,
                'group'    => $groupName,
                'photo'    => $photoSrc,
                'rawCells' => $cells,
            ];
        }
    }

    return [
        'title'     => $title,
        'elapsed'   => $htmlElapsed,
        'remaining' => $htmlRemaining,
        'frozen'    => $htmlFrozen,
        'stopped'   => $htmlStopped,
        'updated'   => $htmlUpdated,
        'problems'  => $problems,
        'rows'      => $rows,
    ];
}

/** Parse virtual teams & chronological `subs` (or `solves`) from a JSON file. */
function parseVirtualJsonSubs(string $filePath, string $defaultGroup, array $problems, ?int $elapsedMins, ?int $freezeAtMins = null): array {
    $raw = readWithRetry($filePath);
    if ($raw === null) return [];
    $decoded = json_decode($raw, true);
    if (!is_array($decoded)) return [];

    $teamList = $decoded['teams'] ?? $decoded['virtual_teams'] ?? (array_is_list($decoded) ? $decoded : []);
    if (!is_array($teamList)) return [];

    $rows = [];
    foreach ($teamList as $vt) {
        if (!is_array($vt)) continue;
        $teamName  = trim((string)($vt['team'] ?? $vt['name'] ?? 'Virtual'));
        $teamGroup = trim((string)($vt['group'] ?? '')) ?: $defaultGroup;
        $teamOrg   = trim((string)($vt['organization'] ?? '')) ?: extractOrgFromName($teamName);
        $photo     = trim((string)($vt['photo'] ?? ''));

        $rawCells = [];
        if (is_array($vt['subs'] ?? null)) {
            $subs = [];
            foreach ($vt['subs'] as $s) {
                if (!is_array($s)) continue;
                $t = (int)($s['time'] ?? 0);
                if ($elapsedMins !== null && $t > $elapsedMins) continue;
                $subs[] = [
                    'problem' => trim((string)($s['problem'] ?? '')),
                    'time'    => $t,
                    'verdict' => strtoupper(trim((string)($s['verdict'] ?? 'WA'))),
                ];
            }
            usort($subs, static fn(array $a, array $b): int => $a['time'] <=> $b['time']);

            foreach ($problems as $idx => $p) {
                $letter = $p['letter'];
                $title  = $p['title'];
                $posStr = (string)($idx + 1);
                $wrong = 0; $accepted = false; $acTime = 0; $pendingFrozen = 0;
                foreach ($subs as $s) {
                    if ($s['problem'] !== $letter && $s['problem'] !== $title && $s['problem'] !== $posStr) continue;
                    if ($freezeAtMins !== null && $s['time'] >= $freezeAtMins) {
                        $pendingFrozen++;
                        if ($s['verdict'] === 'AC') break;
                        continue;
                    }
                    if ($s['verdict'] === 'AC') { $accepted = true; $acTime = $s['time']; break; }
                    $wrong++;
                }
                if (!$accepted && $pendingFrozen > 0) {
                    $rawCells[] = [false, $wrong + $pendingFrozen, 0, true];
                } else {
                    $rawCells[] = [$accepted, $wrong, $accepted ? $acTime : 0, false];
                }
            }
        } else {
            $solves = is_array($vt['solves'] ?? null) ? $vt['solves'] : [];
            foreach ($problems as $idx => $p) {
                $info = $solves[$p['letter']] ?? $solves[$p['title']] ?? $solves[(string)($idx + 1)] ?? null;
                $t = is_array($info) ? (int)($info['time'] ?? 0) : 0;
                if (is_array($info) && ($elapsedMins === null || $t <= $elapsedMins)) {
                    $rawCells[] = [!empty($info['accepted']), (int)($info['wrong'] ?? 0), $t, !empty($info['pending'])];
                } else {
                    $rawCells[] = [false, 0, 0, false];
                }
            }
        }

        $rows[] = [
            'team'     => $teamName,
            'org'      => $teamOrg,
            'group'    => $teamGroup,
            'photo'    => $photo,
            'rawCells' => $rawCells,
        ];
    }
    return $rows;
}

// ---------- Load *.html (real PC^2) and *.json (virtual) group files ----------
$htmlFiles = is_dir($GROUPS_DIR) ? (glob($GROUPS_DIR . '/*.html') ?: []) : [];
$jsonFiles = is_dir($GROUPS_DIR) ? (glob($GROUPS_DIR . '/*.json') ?: []) : [];
sort($htmlFiles, SORT_NATURAL | SORT_FLAG_CASE);
sort($jsonFiles, SORT_NATURAL | SORT_FLAG_CASE);

$groupNames    = [];
$problems      = [];
$allRows       = [];
$virtualJsons  = [];
$rawTitle      = 'The 2026 ICPC Collegiate Programming Contest';
$htmlElapsed   = '';
$htmlRemaining = '';
$htmlFrozen    = '';
$htmlStopped   = '';
$htmlUpdated   = '';

$ignoreLower = array_map('strtolower', $IGNORE_HTML_FILES);

foreach ($htmlFiles as $filePath) {
    $baseName = basename($filePath);
    if (in_array(strtolower($baseName), $ignoreLower, true)) {
        continue; // skip PC^2 built-in summary/template files
    }
    $gName  = pathinfo($filePath, PATHINFO_FILENAME);
    if (is_file($GROUPS_DIR . '/' . $gName . '.json')) {
        continue; // prefer live JSON virtual simulation over static <name>.html
    }
    $parsed = parseGroupHtml($filePath, $gName);
    if (!$parsed['rows'] && !$parsed['problems']) {
        continue;
    }

    if (!in_array($gName, $groupNames, true)) {
        $groupNames[] = $gName;
    }

    if ($parsed['title'] !== null && $rawTitle === 'The 2026 ICPC Collegiate Programming Contest') {
        $rawTitle = $parsed['title'];
    }
    if ($parsed['elapsed'] !== '' && $htmlElapsed === '') $htmlElapsed = $parsed['elapsed'];
    if ($parsed['remaining'] !== '' && $htmlRemaining === '') $htmlRemaining = $parsed['remaining'];
    if ($parsed['frozen'] !== '' && $htmlFrozen === '') $htmlFrozen = $parsed['frozen'];
    if ($parsed['stopped'] !== '' && $htmlStopped === '') $htmlStopped = $parsed['stopped'];
    if ($parsed['updated'] !== '' && $htmlUpdated === '') $htmlUpdated = $parsed['updated'];
    if (!$problems && $parsed['problems']) $problems = $parsed['problems'];

    foreach ($parsed['rows'] as $r) {
        $r['id'] = $gName . '_' . (count($allRows) + 1);
        $allRows[] = $r;
    }
}

foreach ($jsonFiles as $filePath) {
    $baseName = basename($filePath);
    if (in_array(strtolower($baseName), ['virtual_teams.json', 'virtual.json'], true) && is_file($GROUPS_DIR . '/Unofficial.json')) {
        continue; // avoid duplicate sample if Unofficial.json is present
    }
    $rawGroup = pathinfo($filePath, PATHINFO_FILENAME);
    $gName = strtolower($rawGroup) === 'virtual_teams' ? 'Unofficial' : (strtolower($rawGroup) === 'virtual' ? 'Virtual' : $rawGroup);
    if (!in_array($gName, $groupNames, true)) {
        $groupNames[] = $gName;
    }
    $virtualJsons[] = [$filePath, $gName];
}

$pageTitle = $CONTEST_TITLE !== null ? $CONTEST_TITLE : ('Summary - ' . $rawTitle);
if (!$problems) {
    foreach (['A', 'B', 'C'] as $l) $problems[] = ['letter' => $l, 'title' => $l];
}

// ---------- Elapsed Time, Remaining Time, Stopped & Freeze Filtering ----------
$elapsedSeconds   = resolveElapsedSeconds($CONTEST_START_TIME, $htmlElapsed);
$remainingSeconds = parseElapsedSeconds($htmlRemaining);
$isStopped        = $htmlStopped === 'true';

// Advance clock live since PC^2's last HTML export when contest is running
if (!$isStopped && $htmlUpdated !== '' && $elapsedSeconds !== null) {
    $updatedTs = strtotime($htmlUpdated);
    if ($updatedTs !== false) {
        $drift = max(0, time() - $updatedTs);
        // Only apply reasonable drift (up to contest duration)
        if ($drift > 0 && $drift <= $CONTEST_DURATION_MINUTES * 60) {
            $elapsedSeconds = min($CONTEST_DURATION_MINUTES * 60, $elapsedSeconds + $drift);
            if ($remainingSeconds !== null) {
                $remainingSeconds = max(0, $remainingSeconds - $drift);
            }
        }
    }
}

$elapsed = $elapsedSeconds === null ? null : intdiv($elapsedSeconds, 60);
if ($remainingSeconds === null && $elapsedSeconds !== null) {
    $remainingSeconds = max(0, $CONTEST_DURATION_MINUTES * 60 - $elapsedSeconds);
}

$isFrozen = !$UNFREEZE && (
    $htmlFrozen === 'true' ||
    ($FREEZE_MINUTES !== null && $elapsed !== null && $elapsed >= $FREEZE_MINUTES)
);
$virtualFreezeAt = ($isFrozen && $FREEZE_MINUTES !== null) ? $FREEZE_MINUTES : null;

// Compute virtual teams from *.json events inside PHP at the live $elapsed minute
foreach ($virtualJsons as [$jsonPath, $gName]) {
    foreach (parseVirtualJsonSubs($jsonPath, $gName, $problems, $elapsed, $virtualFreezeAt) as $r) {
        $r['id'] = $gName . '_' . (count($allRows) + 1);
        $allRows[] = $r;
    }
}

// Apply elapsed + freeze rules to every cell of every team
foreach ($allRows as &$r) {
    $cells = [];
    foreach ($problems as $i => $_) {
        [$acc, $wrong, $t, $pend] = $r['rawCells'][$i] ?? [false, 0, 0, false];

        // 1. Hide submissions after current contest elapsed time
        if ($elapsed !== null && $t > $elapsed) {
            $cells[] = [false, 0, 0, false];
            continue;
        }

        // 2. Freeze submissions at or after $FREEZE_MINUTES
        if ($isFrozen && $FREEZE_MINUTES !== null && $t >= $FREEZE_MINUTES) {
            $attCount = $acc ? ($wrong + 1) : $wrong;
            $cells[] = [false, $attCount, 0, $attCount > 0];
            continue;
        }

        $cells[] = [$acc, $wrong, $t, $pend];
    }
    $r['cells'] = $cells;
    unset($r['rawCells']);
}
unset($r);

// ---------- Filter by Selected Group ----------
$selectedGroup = isset($_GET['group']) ? trim((string)$_GET['group']) : 'all';
$validViews    = array_merge(['all', 'official-summary'], $groupNames);
if (!in_array($selectedGroup, $validViews, true)) {
    $selectedGroup = 'all';
}

$unofficialLower = array_map('strtolower', $UNOFFICIAL_GROUPS);
$rows = array_values(array_filter($allRows, static function (array $r) use ($selectedGroup, $unofficialLower): bool {
    if ($selectedGroup === 'all') return true;
    if ($selectedGroup === 'official-summary') {
        return !in_array(strtolower($r['group']), $unofficialLower, true);
    }
    return strcasecmp($r['group'], $selectedGroup) === 0;
}));

// ---------- Compute totals, first-to-solve, ranking ----------
$firstSolve = array_fill(0, count($problems), PHP_INT_MAX);
foreach ($rows as &$r) {
    $solved = 0; $penalty = 0; $attempts = 0; $last = 0;
    foreach ($r['cells'] as $i => [$acc, $wrong, $t, $pend]) {
        if ($acc) {
            $solved++;
            $penalty  += $t + $PENALTY_PER_WRONG * $wrong;
            $attempts += $wrong + 1;
            $last      = max($last, $t);
            $firstSolve[$i] = min($firstSolve[$i], $t);
        } else {
            $attempts += $wrong;
        }
    }
    $r += ['solved' => $solved, 'penalty' => $penalty, 'attempts' => $attempts, 'last' => $last];
}
unset($r);

usort($rows, static fn(array $a, array $b): int =>
    [$b['solved'], $a['penalty'], $a['last'], strtolower($a['team'])]
    <=> [$a['solved'], $b['penalty'], $b['last'], strtolower($b['team'])]
);

$rank = 0; $prevKey = null;
foreach ($rows as $i => &$r) {
    $key = $r['solved'] . ':' . $r['penalty'] . ':' . $r['last'];
    if ($key !== $prevKey) { $rank = $i + 1; $prevKey = $key; }
    $r['rank'] = $rank;
}
unset($r);

$probStats   = [];
$grandAtt    = 0;
$grandSolved = 0;
foreach ($problems as $i => $_) {
    $att = 0; $sol = 0;
    foreach ($rows as $r) {
        [$acc, $wrong] = $r['cells'][$i];
        $att += $acc ? $wrong + 1 : $wrong;
        if ($acc) $sol++;
    }
    $grandAtt    += $att;
    $grandSolved += $sol;
    $probStats[]  = [$att, $firstSolve[$i] === PHP_INT_MAX ? null : $firstSolve[$i], $sol];
}

$remainingDisplay = $remainingSeconds === null
    ? '--:--:--'
    : sprintf('%d:%02d:%02d', intdiv($remainingSeconds, 3600), intdiv($remainingSeconds % 3600, 60), $remainingSeconds % 60);
$updatedDisplay = $htmlUpdated !== '' ? $htmlUpdated : gmdate('D M d H:i:s \U\T\C Y');
$rankingMode    = $selectedGroup === 'official-summary' ? 'official' : 'all';
?>
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="<?= (int)$REFRESH_SECONDS ?>">
<title><?= h($pageTitle) ?></title>
<style>
:root {
  color-scheme: light;
  --page-bg: #f8f9fa; --surface: #ffffff; --surface-muted: #f8f9fa;
  --text: #333333; --text-muted: #6c757d; --border: #e9ecef; --border-strong: #dee2e6;
  --brand: #495057; --brand-dark: #2c3e50; --brand-darker: #34495e; --focus: #ffbf47;
  --freeze-bg: #fff4df; --freeze-border: #c46a00; --freeze-text: #6f3600;
  --row-hover: #f8f9fa; --status-empty: #ffffff; --status-attempted: #ff9999;
  --status-solved: #99ff99; --status-pending: #9999ff; --status-first: #008800;
  --status-first-text: #ffffff; --problem-color: #808080; --radius: 0.625rem;
  --content-width: 118rem; --shadow: 0 0.125rem 0.625rem rgb(0 0 0 / 10%);
}
*, *::before, *::after { box-sizing: border-box; }
html { min-width: 20rem; background: var(--page-bg); }
body.scoreboard-page {
  min-height: 100vh; margin: 0; padding: 1.25rem;
  background: var(--page-bg); color: var(--text);
  font-family: "Segoe UI", Tahoma, Geneva, Verdana, sans-serif; line-height: 1.6;
}
body.modal-open { overflow: hidden; }
a { color: var(--brand); }
a:hover { color: var(--brand-dark); }
button { font: inherit; }
[hidden], .hidden { display: none !important; }
.visually-hidden {
  position: absolute; top: 0; left: 0; width: 1px; height: 1px;
  padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0);
  white-space: nowrap; border: 0;
}
:where(a, button, [tabindex]):focus-visible { outline: 3px solid var(--focus); outline-offset: 2px; }

#header {
  max-width: var(--content-width); margin: 0 auto 1.25rem; overflow: hidden;
  border-radius: var(--radius);
  background: linear-gradient(135deg, var(--brand-dark), var(--brand-darker));
  color: #ffffff; box-shadow: 0 0.25rem 0.9375rem rgb(0 0 0 / 20%);
}
#header .header-inner {
  display: grid; grid-template-columns: 14rem minmax(12rem, 1fr) 9.1rem;
  gap: 1.25rem; align-items: center; padding: 1.25rem; text-align: center;
}
#header .site-logo, #header .site-flag {
  display: block; max-width: 100%; height: 5.75rem; object-fit: contain; margin: auto;
}
#header .site-logo { width: 14rem; }
#header .site-flag { width: 9.1rem; }
#header h1 {
  margin: 0; color: #ffffff; font-family: Helvetica, Arial, sans-serif;
  font-size: 1.75rem; font-weight: 600; line-height: 1.5;
  text-shadow: 0 0.125rem 0.625rem rgb(0 0 0 / 20%);
}
.timer-section { margin-top: 0.9375rem; padding-top: 0.9375rem; border-top: 1px solid rgb(255 255 255 / 20%); }
.timer-label {
  display: block; margin-bottom: 0.375rem; color: #ffffff; font-size: 0.6875rem;
  font-weight: 600; letter-spacing: 0.125rem; opacity: 0.9; text-transform: uppercase;
}
.timer-display {
  display: inline-block; margin: 0; padding: 0.5rem 1rem;
  border: 2px solid rgb(255 255 255 / 30%); border-radius: 0.5rem;
  background: rgb(255 255 255 / 15%); font-family: "Courier New", monospace;
  font-size: 1.75rem; font-variant-numeric: tabular-nums; font-weight: 700;
  letter-spacing: 0.125rem; line-height: 1.6;
  text-shadow: 0 0.125rem 0.625rem rgb(0 0 0 / 20%);
}

.freeze-banner {
  display: flex; max-width: var(--content-width); margin: 0 auto 1rem; padding: 0.75rem 1rem;
  align-items: center; justify-content: center; gap: 0.5rem;
  border: 1px solid var(--freeze-border); border-left-width: 0.35rem;
  border-radius: var(--radius); background: var(--freeze-bg); color: var(--freeze-text);
  box-shadow: var(--shadow); text-align: center;
}
.freeze-banner strong { font-size: 1.05rem; }

.scoreboard-nav {
  display: flex; max-width: var(--content-width); margin: 0 auto 1rem; overflow: hidden;
  border: 1px solid var(--border); border-radius: var(--radius);
  background: var(--surface); box-shadow: var(--shadow);
}
.scoreboard-nav .nav-title {
  flex: 0 0 auto; margin: 0; padding: 0.75rem 1rem;
  border-right: 1px solid var(--border); background: var(--surface);
  color: var(--brand); font-size: 1rem; font-weight: 500;
}
.scoreboard-nav .nav-list {
  display: flex; flex: 1 1 auto; flex-wrap: wrap; gap: 0.25rem;
  align-items: center; margin: 0; padding: 0.45rem; list-style: none;
}
.scoreboard-nav .nav-list a {
  display: block; padding: 0.4rem 0.65rem; border-radius: 0.35rem;
  color: var(--brand); font-size: 0.86rem; font-weight: 600; text-decoration: none;
  transition: background-color 140ms ease, color 140ms ease;
}
.scoreboard-nav .nav-list a:hover { background: var(--surface-muted); color: var(--brand-dark); }
.scoreboard-nav .nav-list a[aria-current="page"],
.scoreboard-nav .nav-list a.active { background: #e9ecef; color: var(--brand-dark); }

.legend-container {
  display: flex; max-width: var(--content-width); margin: 0 auto 1rem; padding: 0.7rem 1rem;
  gap: 0.75rem 1.4rem; align-items: center; justify-content: center; flex-wrap: wrap;
  border: 1px solid var(--border); border-radius: var(--radius);
  background: var(--surface); box-shadow: var(--shadow);
}
.legend-item {
  display: inline-flex; gap: 0.45rem; align-items: center;
  color: var(--text-muted); font-size: 0.86rem; font-weight: 600; white-space: nowrap;
}
.legend-swatch { display: inline-block; width: 0.75rem; height: 0.75rem; flex: 0 0 auto; border-radius: 50%; }
.legend-label {
  display: inline-block; min-width: 3.75rem; padding: 0.375rem 0.625rem;
  border: 1px solid rgb(0 0 0 / 10%); border-radius: 0.375rem;
  color: var(--text); font-size: 0.8125rem; font-weight: 500; text-align: center;
}

.scoreboard-scroll {
  max-width: var(--content-width); margin: 0 auto 1rem; overflow-x: auto;
  overscroll-behavior-inline: contain; border: 1px solid var(--border);
  border-radius: var(--radius); background: var(--surface); box-shadow: var(--shadow);
}
table.scoreboard {
  width: 100%; min-width: 70rem; table-layout: fixed;
  border-collapse: separate; border-spacing: 0;
  color: var(--text); font-size: 0.84rem; font-variant-numeric: tabular-nums;
}
.scoreboard th, .scoreboard td {
  height: 3.25rem; padding: 0.45rem 0.4rem; border-bottom: 1px solid var(--border);
  overflow: hidden; text-align: center; text-overflow: ellipsis; vertical-align: middle;
}
.scoreboard thead th {
  background: var(--surface-muted); color: var(--brand);
  font-size: 0.875rem; font-weight: 600; letter-spacing: 0.0625rem; text-transform: uppercase;
}
.scoreboard thead tr:first-child th { border-bottom: 2px solid var(--border-strong); }
.scoreboard tbody tr:last-child td, .scoreboard tfoot tr:last-child > * { border-bottom: 0; }

.scoreboard col.col-photo, .scoreboard .team-photo, .scoreboard .photo-heading { width: 4.6rem; }
.scoreboard col.col-rank, .scoreboard col.col-solved, .scoreboard col.col-penalty, .scoreboard col.col-total,
.scoreboard .team-rank, .scoreboard .team-solved, .scoreboard .team-time, .scoreboard .team-total { width: 4.8rem; }
.scoreboard col.col-team, .scoreboard .team-name { width: 18rem; text-align: left; }
.scoreboard col.col-problem, .scoreboard .problem-heading, .scoreboard .problem-cell { width: 4.65rem; }

.scoreboard .problem-cell {
  padding: 0.25rem 0.15rem; border: 0.65rem solid transparent;
  border-right-width: 0.3rem; border-left-width: 0.3rem;
  border-radius: 0.95rem; background-clip: padding-box; white-space: nowrap;
}
.scoreboard tbody tr:nth-child(even) > td:not(.problem-cell) { background: #fbfcfd; }
.scoreboard .team-row { cursor: pointer; }
.scoreboard .team-row:hover > td:not(.problem-cell),
.scoreboard .team-row:focus-within > td:not(.problem-cell) { background: var(--row-hover); }

.team-button {
  display: block; width: 100%; padding: 0.3125rem 0.625rem; border: 0;
  background: transparent; border-radius: 0.3125rem; color: var(--brand);
  font-weight: 600; line-height: 1.3; text-align: left; cursor: pointer;
}
.team-button:hover { background: var(--surface-muted); color: var(--brand); }
.team-photo img {
  display: block; width: 3rem; height: 3rem; margin: auto;
  border: 1px solid var(--border); border-radius: 0.9375rem;
  background: var(--surface); object-fit: contain;
}

.problem-marker {
  position: relative; display: inline-grid; width: 2.1875rem; height: 3.75rem;
  place-items: center; border: 2px solid var(--problem-color); border-radius: 50%;
  background: radial-gradient(circle at 30% 30%, rgb(255 255 255 / 35%), transparent 58%), var(--problem-color);
  color: var(--problem-text, #333333); font-size: 0.75rem; font-weight: 500;
  letter-spacing: 0.0625rem; line-height: 1;
  box-shadow: 0 0.25rem 0.5rem rgb(0 0 0 / 20%), inset 0 -0.125rem 0.25rem rgb(0 0 0 / 10%);
}
.problem-marker::after {
  position: absolute; bottom: -0.9375rem; left: 50%; width: 0.125rem; height: 0.9375rem;
  border-radius: 1px; background: #8b7355; content: ""; transform: translateX(-50%);
}
.problem-letter { position: relative; z-index: 1; }
.scoreboard .problem-heading { height: 5.75rem; overflow: visible; }
.scoreboard-colors > * {
  height: 2rem; padding-block: 0.25rem; background: var(--surface-muted);
  color: var(--text-muted); font-size: 0.7rem; line-height: 1.1; white-space: normal;
  text-transform: none; letter-spacing: 0;
}

.problem-cell.status-empty, .legend-swatch.status-empty, .legend-label.status-empty { background-color: var(--status-empty); }
.problem-cell.status-empty { outline: 1px solid var(--border); outline-offset: -0.7rem; }
.problem-cell.status-attempted, .legend-swatch.status-attempted, .legend-label.status-attempted { background-color: var(--status-attempted); }
.problem-cell.status-solved, .legend-swatch.status-solved, .legend-label.status-solved { background-color: var(--status-solved); }
.problem-cell.status-pending, .legend-swatch.status-pending, .legend-label.status-pending { background-color: var(--status-pending); }
.problem-cell.status-first, .legend-swatch.status-first, .legend-label.status-first {
  background-color: var(--status-first); color: var(--status-first-text); font-weight: 800;
}
.scoreboard tfoot > tr > * {
  height: auto; padding: 0.65rem; background: var(--surface-muted);
  color: var(--text-muted); font-size: 0.76rem; font-weight: 600;
}

.modal-overlay {
  position: fixed; z-index: 1000; inset: 0; display: none; padding: 1rem;
  overflow-y: auto; place-items: center; background: rgb(8 18 28 / 72%);
}
.modal-overlay.is-open:not([hidden]) { display: grid; }
.modal-panel {
  display: none; width: min(42rem, 100%); max-height: calc(100vh - 2rem);
  grid-template-rows: auto minmax(0, 1fr); overflow: hidden;
  border: 1px solid var(--border-strong); border-radius: 1.25rem;
  background: var(--surface); box-shadow: 0 1rem 3rem rgb(0 0 0 / 30%);
}
.modal-panel.is-open { display: grid; }
.modal-header {
  position: relative; padding: 1.2rem 3.5rem 1.1rem;
  background: linear-gradient(135deg, var(--brand-dark), var(--brand-darker));
  color: #ffffff; text-align: center;
}
.close-btn {
  position: absolute; top: 0.7rem; right: 0.7rem; display: inline-grid;
  width: 2.25rem; height: 2.25rem; padding: 0; place-items: center;
  border: 1px solid rgb(255 255 255 / 45%); border-radius: 50%;
  background: rgb(255 255 255 / 12%); color: #ffffff; font-size: 1.45rem;
  line-height: 1; cursor: pointer;
}
.close-btn:hover { background: #ffffff; color: var(--brand-dark); }
#teamPhoto {
  width: 8rem; height: 8rem; margin: 0 auto 0.75rem; overflow: hidden;
  border: 3px solid #ffffff; border-radius: 0.65rem; background: var(--surface);
}
#teamPhotoImage { display: block; width: 100%; height: 100%; object-fit: contain; }
#teamName { margin: 0; font-size: 1.35rem; font-weight: 750; line-height: 1.2; }
#orgName { margin: 0.25rem 0 0; color: rgb(255 255 255 / 82%); font-size: 0.9rem; }
#teamRank { margin: 0.4rem 0 0; font-size: 0.95rem; font-weight: 700; }
.modal-content { min-height: 0; padding: 1rem; overflow-y: auto; }
#teamStatus { border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface-muted); }
.status-section { padding: 1rem; }
.status-title {
  margin: 0 0 0.65rem; padding-bottom: 0.45rem; border-bottom: 2px solid var(--border);
  color: #344250; font-size: 0.78rem; font-weight: 800; letter-spacing: 0.06em; text-transform: uppercase;
}
.status-content { display: grid; gap: 0.65rem; }
.status-row { margin: 0; display: grid; grid-template-columns: minmax(8.5rem, auto) minmax(2.5rem, auto) auto 1fr; gap: 0.55rem; align-items: center; }
.status-label { color: var(--text-muted); font-weight: 650; }
.status-value { font-weight: 800; }
.problems-list { display: flex; min-width: 0; gap: 0.35rem; flex-wrap: wrap; }
.problem-tag, .fts-count {
  display: inline-flex; min-width: 1.75rem; min-height: 1.55rem; padding: 0.15rem 0.45rem;
  align-items: center; justify-content: center; border-radius: 999px;
  font-size: 0.76rem; font-weight: 800; line-height: 1.1;
}
.problem-tag { border: 1px solid #9fc9aa; background: #e2f4e6; color: #155c2c; }
.fts-count { background: var(--status-first); color: var(--status-first-text); }

.scoreboard-footer {
  max-width: var(--content-width); margin: 0 auto; padding: 0.8rem 1rem;
  border-top: 1px solid var(--border); color: var(--text-muted); font-size: 0.78rem; text-align: center;
}
.scoreboard-footer p { margin: 0.25rem 0; }

@media (max-width: 768px) {
  body.scoreboard-page { padding: 0; }
  #header { margin-bottom: 0.65rem; border-radius: 0; }
  #header .header-inner { grid-template-columns: 4.25rem minmax(0, 1fr) 4.25rem; gap: 0.55rem; padding: 0.75rem 0.55rem; }
  #header .site-logo, #header .site-flag { width: 4.25rem; height: 3.5rem; }
  #header h1 { margin: 0.625rem 0; font-size: 1.125rem; }
  .timer-display { padding: 0.375rem 0.75rem; font-size: 1.25rem; }
  .scoreboard-nav { margin: 0 0.5rem 0.65rem; flex-direction: column; }
  .scoreboard-nav .nav-title { width: 100%; padding: 0.5rem 0.75rem; border-right: 0; border-bottom: 1px solid var(--border); text-align: center; }
  .scoreboard-nav .nav-list { width: 100%; flex-wrap: nowrap; overflow-x: auto; white-space: nowrap; }
  .legend-container, .freeze-banner { margin: 0 0.5rem 0.65rem; }
  .scoreboard-scroll { border-radius: 0; border-inline: 0; }
}
</style>
</head>
<body class="scoreboard-page" data-scoreboard-view="<?= h($selectedGroup) ?>">

<header id="header" class="scoreboard-header-shell">
  <div class="header-inner">
    <div>
      <?php if ($LOGO_LEFT && is_file(__DIR__ . '/' . $LOGO_LEFT)): ?>
        <img class="site-logo" src="<?= h($LOGO_LEFT) ?>" width="225" height="92" alt="Logo">
      <?php endif; ?>
    </div>
    <div class="header-title">
      <h1><?= h($pageTitle) ?></h1>
      <div class="timer-section">
        <span class="timer-label">Remaining time<?= $isStopped ? ' (Stopped)' : '' ?></span>
        <span class="timer-display" id="remainingTimer" data-stopped="<?= $isStopped ? 'true' : 'false' ?>" data-seconds="<?= $remainingSeconds === null ? '' : $remainingSeconds ?>"><?= h($remainingDisplay) ?></span>
      </div>
    </div>
    <div>
      <?php if ($LOGO_RIGHT && is_file(__DIR__ . '/' . $LOGO_RIGHT)): ?>
        <img class="site-flag" src="<?= h($LOGO_RIGHT) ?>" width="145" height="92" alt="Flag">
      <?php endif; ?>
    </div>
  </div>
</header>

<?php if ($isFrozen): ?>
<aside class="freeze-banner" role="status">
  <strong>Scoreboard is frozen</strong>
  <span>Submissions made during the blind period (from <?= sprintf('%d:%02d:00', intdiv((int)$FREEZE_MINUTES, 60), (int)$FREEZE_MINUTES % 60) ?>) are shown as pending.</span>
</aside>
<?php endif; ?>

<nav class="scoreboard-nav" aria-label="Scoreboard views">
  <span class="nav-title">Groups</span>
  <ul class="nav-list">
    <li>
      <a href="?group=all"<?= $selectedGroup === 'all' ? ' aria-current="page" class="active"' : '' ?>>All groups</a>
    </li>
    <?php foreach ($groupNames as $gName): ?>
      <li>
        <a href="?group=<?= urlencode($gName) ?>"<?= strcasecmp($selectedGroup, $gName) === 0 ? ' aria-current="page" class="active"' : '' ?>><?= h($gName) ?></a>
      </li>
    <?php endforeach; ?>
    <li>
      <a href="?group=official-summary"<?= $selectedGroup === 'official-summary' ? ' aria-current="page" class="active"' : '' ?>>Official summary</a>
    </li>
  </ul>
</nav>

<aside class="legend-container" aria-label="Problem status legend">
  <span class="legend-item"><span class="legend-swatch status-first" aria-hidden="true"></span><span class="legend-label status-first">First to solve</span></span>
  <span class="legend-item"><span class="legend-swatch status-solved" aria-hidden="true"></span><span class="legend-label status-solved">Solved</span></span>
  <span class="legend-item"><span class="legend-swatch status-attempted" aria-hidden="true"></span><span class="legend-label status-attempted">Attempted</span></span>
  <span class="legend-item"><span class="legend-swatch status-pending" aria-hidden="true"></span><span class="legend-label status-pending">Pending</span></span>
</aside>

<main>
  <p id="scoreboard-help" class="visually-hidden">Select a team name to view its contest statistics.</p>
  <div class="scoreboard-scroll" role="region" aria-label="Contest standings" aria-describedby="scoreboard-help" tabindex="0">
    <table class="scoreboard" data-ranking="<?= h($rankingMode) ?>">
      <caption class="visually-hidden"><?= h($pageTitle) ?></caption>
      <colgroup>
        <col class="col-photo"><col class="col-rank"><col class="col-team"><col class="col-solved"><col class="col-penalty">
        <?php foreach ($problems as $idx => $_): ?><col class="col-problem problem-<?= $idx + 1 ?>"><?php endforeach; ?>
        <col class="col-total">
      </colgroup>
      <thead>
        <tr class="scoreboard-header">
          <th class="photo-heading" scope="col">Photo</th>
          <th scope="col">Rank</th>
          <th scope="col">Team</th>
          <th scope="col">Solved</th>
          <th scope="col">Penalty</th>
          <?php foreach ($problems as $idx => $p):
              [$hex] = $PROBLEM_COLORS[$p['letter']] ?? ['#808080', 'Gray']; ?>
            <th class="problem-heading problem-<?= $idx + 1 ?>" scope="col" title="<?= h($p['letter'] . '. ' . $p['title']) ?>">
              <span class="problem-marker" style="--problem-color:<?= h($hex) ?>;--problem-text:<?= textColorFor($hex) ?>">
                <span class="problem-letter"><?= h($p['letter']) ?></span>
              </span>
              <span class="visually-hidden">: <?= h($p['letter'] . '. ' . $p['title']) ?></span>
            </th>
          <?php endforeach; ?>
          <th scope="col"><span aria-hidden="true">Att/Solv</span><span class="visually-hidden">Total attempts and solves</span></th>
        </tr>
        <tr class="scoreboard-colors">
          <th colspan="5" scope="row">Problem colors</th>
          <?php foreach ($problems as $idx => $p): ?>
            <th class="problem-color problem-<?= $idx + 1 ?>" scope="col">
              <span class="problem-color-name"><?= h(($PROBLEM_COLORS[$p['letter']] ?? [null, ''])[1]) ?></span>
            </th>
          <?php endforeach; ?>
          <th scope="col"><span class="visually-hidden">Totals</span></th>
        </tr>
      </thead>
      <tbody class="team-rows">
        <?php if (!$rows): ?>
          <tr><td colspan="<?= 6 + count($problems) ?>">No teams found. Put <code>*.html</code> group files in <code><?= h($GROUPS_DIR) ?></code>.</td></tr>
        <?php endif; ?>
        <?php foreach ($rows as $r):
            $solvedList = []; $ftsList = [];
            foreach ($r['cells'] as $i => [$acc, , $t]) {
                if ($acc) {
                    $solvedList[] = $problems[$i]['letter'];
                    if ($probStats[$i][1] === $t) $ftsList[] = $problems[$i]['letter'];
                }
            }
            $isUnofficial = in_array(strtolower($r['group']), $unofficialLower, true);
            $avatarSrc = $r['photo'] !== '' ? $r['photo'] : avatarDataUri($r['team'], $isUnofficial);
            $fallbackAvatar = avatarDataUri($r['team'], $isUnofficial);
        ?>
          <tr class="team-row"
              tabindex="0"
              data-team-id="<?= h($r['id']) ?>"
              data-team-name="<?= h($r['team']) ?>"
              data-organization="<?= h($r['org'] !== '' ? $r['org'] : $r['group']) ?>"
              data-group="<?= h($r['group']) ?>"
              data-rank="<?= $r['rank'] ?>"
              data-solved="<?= $r['solved'] ?>"
              data-penalty="<?= $r['penalty'] ?>"
              data-last-solved="<?= $r['last'] ?>"
              data-photo-src="<?= h($avatarSrc) ?>"
              data-fallback-src="<?= h($fallbackAvatar) ?>"
              data-solved-problems="<?= h(implode(',', $solvedList)) ?>"
              data-fts-problems="<?= h(implode(',', $ftsList)) ?>">
            <td class="team-photo">
              <img class="team-photo-image" width="56" height="56" loading="lazy" decoding="async"
                   src="<?= h($avatarSrc) ?>" data-fallback-src="<?= h($fallbackAvatar) ?>"
                   alt="<?= h('Photo of ' . $r['team']) ?>">
            </td>
            <td class="team-stat team-rank"><?= $r['rank'] ?></td>
            <td class="team-name">
              <button class="team-button" type="button" aria-haspopup="dialog"><?= h($r['team']) ?></button>
            </td>
            <td class="team-stat team-solved"><?= $r['solved'] ?></td>
            <td class="team-stat team-time"><?= $r['penalty'] ?></td>
            <?php foreach ($r['cells'] as $i => [$acc, $wrong, $t, $pend]):
                if ($acc) {
                    $cls = ($probStats[$i][1] === $t) ? 'status-first' : 'status-solved';
                    $txt = ($wrong + 1) . '/' . $t;
                } elseif ($pend && $wrong > 0) {
                    $cls = 'status-pending'; $txt = $wrong . '/--';
                } elseif ($wrong > 0) {
                    $cls = 'status-attempted'; $txt = $wrong . '/--';
                } else {
                    $cls = 'status-empty'; $txt = '0/--';
                } ?>
              <td class="problem-cell <?= $cls ?>"><?= $txt ?></td>
            <?php endforeach; ?>
            <td class="team-stat team-total"><?= $r['attempts'] ?>/<?= $r['solved'] ?></td>
          </tr>
        <?php endforeach; ?>
      </tbody>
      <tfoot>
        <tr class="scoreboard-summary">
          <th colspan="3" scope="row">Submitted / first solve / total solved</th>
          <td></td>
          <td></td>
          <?php foreach ($probStats as $idx => [$att, $first, $sol]): ?>
            <td class="problem-summary problem-<?= $idx + 1 ?>"><?= $att ?>/<?= $first === null ? '--' : $first ?>/<?= $sol ?></td>
          <?php endforeach; ?>
          <td class="summary-total"><?= $grandAtt ?>/<?= $grandSolved ?></td>
        </tr>
      </tfoot>
    </table>
  </div>
</main>

<div id="modal-overlay" class="modal-overlay" aria-hidden="true" hidden="hidden">
  <section id="floating-element" class="modal-panel" role="dialog" aria-modal="true" aria-labelledby="teamName" tabindex="-1">
    <div class="modal-header">
      <button class="close-btn" type="button" data-modal-close="true" aria-label="Close team details">&times;</button>
      <div class="modal-team-summary">
        <div id="teamPhoto" class="modal-team-photo">
          <img id="teamPhotoImage" src="" width="320" height="320" alt="Team photo">
        </div>
        <h2 id="teamName"></h2>
        <p id="orgName"></p>
        <p id="teamRank"></p>
      </div>
    </div>
    <div class="modal-content">
      <div id="teamStatus">
        <section class="status-section" aria-labelledby="contestStatisticsTitle">
          <h3 class="status-title" id="contestStatisticsTitle">Contest statistics</h3>
          <div class="status-content">
            <p class="status-row">
              <span class="status-label">Problems solved:</span>
              <span class="status-value" id="problemsSolvedCount">0</span>
              <span></span>
              <span class="problems-list" id="problemsSolvedList"></span>
            </p>
            <p class="status-row">
              <span class="status-label">Penalty:</span>
              <span class="status-value" id="penaltiesCount">0</span>
              <span></span>
              <span></span>
            </p>
            <p class="status-row">
              <span class="status-label">First to solve:</span>
              <span class="status-value" id="ftsCount">0</span>
              <span class="fts-count" id="ftsBadge" hidden="hidden">FTS</span>
              <span class="problems-list" id="ftsProblemsList"></span>
            </p>
          </div>
        </section>
      </div>
    </div>
  </section>
</div>

<footer class="scoreboard-footer">
  <p>
    <strong>Installed and configured by ACPC.</strong><br>
    Scoreboard powered by <a href="https://pc2ccs.github.io/">CSUS PC&sup2;</a><br>
    Last updated: <?= h($updatedDisplay) ?>
  </p>
</footer>

<script>
(() => {
  "use strict";
  const overlay = document.getElementById("modal-overlay");
  const dialog = document.getElementById("floating-element");
  const $ = (id) => document.getElementById(id);
  const split = (v) => String(v || "").split(",").map((s) => s.trim()).filter(Boolean);

  function fillTags(id, items) {
    const el = $(id);
    if (!el) return;
    el.replaceChildren();
    if (!items.length) { el.textContent = "\u2014"; return; }
    items.forEach((label) => {
      const tag = document.createElement("span");
      tag.className = "problem-tag";
      tag.textContent = label;
      el.appendChild(tag);
    });
  }

  function openModal(row) {
    const d = row.dataset;
    const solved = split(d.solvedProblems);
    const fts = split(d.ftsProblems);
    $("teamName").textContent = d.teamName || "";
    $("orgName").textContent = d.organization || "";
    $("teamRank").textContent = d.rank ? `Rank #${d.rank}` : "Rank \u2014";
    $("problemsSolvedCount").textContent = d.solved || "0";
    $("penaltiesCount").textContent = d.penalty || "0";
    $("ftsCount").textContent = String(fts.length);
    const badge = $("ftsBadge");
    if (badge) badge.hidden = fts.length === 0;
    fillTags("problemsSolvedList", solved);
    fillTags("ftsProblemsList", fts);

    const img = $("teamPhotoImage");
    if (img) {
      img.src = d.photoSrc || d.fallbackSrc || "";
      img.onerror = () => { if (d.fallbackSrc && img.src !== d.fallbackSrc) img.src = d.fallbackSrc; };
    }

    overlay.hidden = false;
    overlay.setAttribute("aria-hidden", "false");
    overlay.classList.add("is-open");
    dialog.classList.add("is-open");
    document.body.classList.add("modal-open");
  }

  function closeModal() {
    if (!overlay || overlay.hidden) return;
    overlay.classList.remove("is-open");
    dialog.classList.remove("is-open");
    overlay.setAttribute("aria-hidden", "true");
    overlay.hidden = true;
    document.body.classList.remove("modal-open");
  }

  document.querySelectorAll(".team-photo-image").forEach((img) => {
    img.addEventListener("error", () => {
      const fb = img.dataset.fallbackSrc;
      if (fb && img.src !== fb) img.src = fb;
    });
  });

  document.addEventListener("click", (e) => {
    const closeBtn = e.target.closest("[data-modal-close], .close-btn");
    if (closeBtn) { closeModal(); return; }
    if (e.target === overlay) { closeModal(); return; }
    const row = e.target.closest(".team-row");
    if (row) openModal(row);
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
    if ((e.key === "Enter" || e.key === " ") && e.target.matches?.(".team-row")) {
      e.preventDefault();
      openModal(e.target);
    }
  });
  const timerEl = document.getElementById("remainingTimer");
  if (timerEl && timerEl.dataset.seconds !== "" && timerEl.dataset.stopped !== "true") {
    let sec = Number(timerEl.dataset.seconds);
    if (Number.isFinite(sec)) {
      setInterval(() => {
        if (sec > 0) sec -= 1;
        const h = Math.floor(sec / 3600);
        const m = String(Math.floor((sec % 3600) / 60)).padStart(2, "0");
        const s = String(sec % 60).padStart(2, "0");
        timerEl.textContent = `${h}:${m}:${s}`;
      }, 1000);
    }
  }
})();
</script>
</body>
</html>
