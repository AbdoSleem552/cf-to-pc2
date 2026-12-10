<?xml version="1.0" encoding="UTF-8"?>
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
  <xsl:output method="html" encoding="UTF-8" indent="yes" />

  <xsl:template match="/contestStandings">
    <html>
      <head>
        <meta charset="UTF-8" />
        <title><xsl:value-of select="standingsHeader/@title" /></title>
      </head>
      <body data-elapsed="{standingsHeader/@elapsedTime}"
            data-elapsed-secs="{standingsHeader/@elapsedSecs}"
            data-remaining="{standingsHeader/@remainingTime}"
            data-remaining-secs="{standingsHeader/@remainingSecs}"
            data-frozen="{standingsHeader/@isFrozen}"
            data-stopped="{standingsHeader/@isStopped}"
            data-running="{standingsHeader/@isRunning}"
            data-updated="{standingsHeader/@currentDate}">
        <h2><xsl:value-of select="standingsHeader/@title" /></h2>
        <table>
          <thead>
            <tr>
              <th>Rank</th>
              <th>Name</th>
              <th>Solved</th>
              <th>Time</th>
              <xsl:for-each select="standingsHeader/problem">
                <th>
                  <xsl:choose>
                    <xsl:when test="@shortName"><xsl:value-of select="@shortName" /></xsl:when>
                    <xsl:otherwise><xsl:value-of select="@title" /></xsl:otherwise>
                  </xsl:choose>
                </th>
              </xsl:for-each>
              <th>Total att/solv</th>
            </tr>
          </thead>
          <tbody>
            <xsl:for-each select="teamStanding">
              <tr>
                <td><xsl:value-of select="@rank" /></td>
                <td><xsl:value-of select="@teamName" /></td>
                <td><xsl:value-of select="@solved" /></td>
                <td><xsl:value-of select="@points" /></td>
                <xsl:for-each select="problemSummaryInfo">
                  <td>
                    <xsl:choose>
                      <xsl:when test="@isPending = 'true'">
                        <xsl:attribute name="class">pending</xsl:attribute>
                        <xsl:value-of select="@attempts" />/--
                      </xsl:when>
                      <xsl:when test="@isSolved = 'true'">
                        <xsl:value-of select="@attempts" />/<xsl:value-of select="@solutionTime" />
                      </xsl:when>
                      <xsl:when test="@attempts &gt; 0">
                        <xsl:value-of select="@attempts" />/--
                      </xsl:when>
                      <xsl:otherwise>0/--</xsl:otherwise>
                    </xsl:choose>
                  </td>
                </xsl:for-each>
                <td><xsl:value-of select="@totalAttempts" />/<xsl:value-of select="@solved" /></td>
              </tr>
            </xsl:for-each>
          </tbody>
        </table>
      </body>
    </html>
  </xsl:template>
</xsl:stylesheet>
