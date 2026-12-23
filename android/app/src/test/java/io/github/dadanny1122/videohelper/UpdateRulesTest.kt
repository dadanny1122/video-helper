package io.github.dadanny1122.videohelper

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** P5-3：新版提示的規則 */
class UpdateRulesTest {
    private val asked = ArrayList<String>()
    private fun refs(vararg t: String) = t.joinToString(",", "[", "]") { """{"ref":"refs/tags/$it"}""" }
    private fun rel(v: String, draft: Boolean = false, file: String = "VideoHelper-Android-$v.apk") =
        """{"tag_name":"android-v$v","draft":$draft,"html_url":"https://evil.example/x","assets":[{"name":"SHA256SUMS"},{"name":"$file"}]}"""
    private fun check(now: String, tags: String, releases: Map<String, String> = emptyMap()) = UpdateRules.check(now) { u ->
        asked += u
        if (u == UpdateRules.TAGS) tags else releases[u.substringAfterLast("android-v")] ?: throw java.io.IOException("HTTP_404")
    }

    @Test fun versionCodeSameAsGradle() {
        assertEquals(100, UpdateRules.code("0.1.0")); assertEquals(10203, UpdateRules.code("1.2.3"))
        for (v in listOf("", "1.2", "1.2.3.4", "1.100.0", "01.2.3", "1.02.3", "1.2.3-dev", "v1.2.3", "99999.1.1", "1.2.3\n")) assertNull(v, UpdateRules.code(v))
    }

    @Test fun newestPublishedWins() {
        val r = check("0.1.1", refs("android-v0.1.0", "android-v0.9.0", "android-v0.10.0", "v1.54.1"), mapOf("0.10.0" to rel("0.10.0"), "0.9.0" to rel("0.9.0")))
        assertEquals(UpdateRules.Newer("0.10.0"), r)                 // 用數字比，不是用字串比
        assertEquals(2, asked.size)
    }

    @Test fun latestAsksOnlyOnce() {
        for (now in listOf("0.1.1", "0.1.1-dev", "0.2.0")) { asked.clear(); assertEquals(UpdateRules.Latest, check(now, refs("android-v0.1.0", "android-v0.1.1"))); assertEquals(listOf(UpdateRules.TAGS), asked) }
        assertEquals(UpdateRules.Latest, check("0.1.0", "[]"))
    }

    @Test fun withdrawnOrUnfinishedSkipped() {
        val tags = refs("android-v0.1.2", "android-v0.1.3", "android-v0.1.4")
        assertEquals(UpdateRules.Newer("0.1.2"), check("0.1.1", tags, mapOf("0.1.4" to rel("0.1.4", draft = true), "0.1.3" to rel("0.1.3", file = "x.apk"), "0.1.2" to rel("0.1.2"))))
        assertEquals(UpdateRules.Latest, check("0.1.1", refs("android-v0.1.2"), mapOf("0.1.2" to rel("0.1.9"))))
        assertEquals(UpdateRules.Latest, check("0.1.1", refs("android-v0.1.2")))                                                 // 收回的版本 GitHub 回 404（P5-5）
        assertEquals(UpdateRules.Newer("0.1.2"), check("0.1.1", refs("android-v0.1.2", "android-v0.1.3"), mapOf("0.1.2" to rel("0.1.2"))))
    }

    @Test fun badAnswersNeverLookLikeAnUpdate() {
        assertEquals(UpdateRules.Failed("HTTP_403"), UpdateRules.check("0.1.1") { if (it == UpdateRules.TAGS) refs("android-v0.1.2") else throw java.io.IOException("HTTP_403") })
        assertEquals(UpdateRules.Failed("HTTP_404"), UpdateRules.check("0.1.1") { throw java.io.IOException("HTTP_404") })       // 連版本清單都查不到
        assertTrue(check("0.1.1", "<html>") is UpdateRules.Failed)
        assertTrue(check("abc", refs("android-v9.9.9")) is UpdateRules.Failed)
        assertEquals(UpdateRules.Latest, check("0.1.1", refs("android-v9.9.9/../../evil", "android-v9.9", "x/android-v9.9.9")))
    }

    @Test fun urlsBuiltFromVersionOnly() {
        assertEquals("https://github.com/dadanny1122/video-helper/releases/tag/android-v0.1.2", UpdateRules.page("0.1.2"))
        assertEquals("https://api.github.com/repos/dadanny1122/video-helper/releases/tags/android-v0.1.2", UpdateRules.releaseApi("0.1.2"))
    }

    @Test fun onceADay() {
        val t = 1_800_000_000_000L
        assertTrue(UpdateRules.due(0, t)); assertFalse(UpdateRules.due(t, t)); assertFalse(UpdateRules.due(t - UpdateRules.DAY_MS + 1, t))
        assertTrue(UpdateRules.due(t - UpdateRules.DAY_MS, t)); assertTrue(UpdateRules.due(t + 1, t))
    }
}
