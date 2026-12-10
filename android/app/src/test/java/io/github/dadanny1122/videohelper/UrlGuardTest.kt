package io.github.dadanny1122.videohelper

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** P2-5a：跟 nexus/tests/unit/test_guard_cases.py 跑同一份 nexus/net/guard_cases.json（工作目錄＝android/app） */
class UrlGuardTest {
    private fun repo(p: String) = File(System.getProperty("user.dir"), "../../$p").canonicalFile
    private val cases = JSONObject(repo("nexus/net/guard_cases.json").readText())
    private val sites = UrlGuard.Sites.fromJson(JSONObject(repo("nexus/net/sites.json").readText()).getJSONArray("sites"))

    private fun each(key: String, f: (JSONObject) -> Unit): Int {
        val a = cases.getJSONArray(key)
        for (i in 0 until a.length()) f(a.getJSONObject(i))
        return a.length()
    }
    private fun JSONObject.expect(): String? = if (isNull("expect")) null else getString("expect")

    @Test fun commonCasesSameAsPython() {
        val n = each("common") { c ->
            assertEquals(c.getString("url"), c.expect(), UrlGuard.check(c.getString("url"), sites, c.getString("kind")))
        }
        assertTrue(n >= 25)
    }

    @Test fun nativeIsStricter() {
        each("native_strict") { c ->
            val url = c.getString("url").let { if (it == "LONG") "https://www.pornhub.com/" + "a".repeat(UrlGuard.MAX_URL) else it }
            assertEquals(c.optString("why"), c.expect(), UrlGuard.check(url, sites, c.getString("kind")))
        }
    }

    @Test fun ipCasesSameAsPython() {
        val n = each("ip") { c -> assertEquals(c.getString("ip"), c.getBoolean("public"), UrlGuard.ipIsPublic(c.getString("ip"))) }
        assertTrue(n >= 30)
    }

    @Test fun mediaMustBelongToRequestingSite() {
        each("site_match") { c ->
            assertEquals("${c.getString("page")} → ${c.getString("media")}", c.expect(),
                UrlGuard.checkMedia(c.getString("page"), c.getString("media"), sites))
        }
    }

    @Test fun sitesFromJsonRejectsBadDomain() {
        val bad = JSONArray("""[{"name":"X","page":["ok.com"],"media":["bad domain.com"]}]""")
        assertTrue(runCatching { UrlGuard.Sites.fromJson(bad) }.isFailure)
    }

    @Test fun hostMatchesSubdomainNotLookalike() {
        assertTrue(UrlGuard.hostMatches("WWW.Pornhub.com.", listOf("pornhub.com")))
        assertFalse(UrlGuard.hostMatches("evilpornhub.com", listOf("pornhub.com")))
        assertFalse(UrlGuard.hostMatches("", listOf("pornhub.com")))
    }

    @Test fun parseIpOnlyCanonicalLiterals() {
        assertEquals(4, UrlGuard.parseIp("8.8.8.8")?.size)
        assertEquals(16, UrlGuard.parseIp("2001:4860:4860::8888")?.size)
        for (s in listOf("08.8.8.8", "8.8.8", "1.2.3.4.5", "1:2:3:4:5:6:7:8:9", "1::2::3", "g::1", "example.com", "12345::1"))
            assertEquals(s, null, UrlGuard.parseIp(s))
    }
}
