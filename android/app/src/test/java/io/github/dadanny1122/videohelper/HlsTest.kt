package io.github.dadanny1122.videohelper

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** P4-1：跟腳本（.github/hls_test.js）跑同一份 .github/hls/cases.json，再加原生端比較嚴的部分（工作目錄＝android/app） */
class HlsTest {
    private val base = "https://cdn.example.com/v/x/index.m3u8"
    private val cases = JSONArray(File(System.getProperty("user.dir"), "../../.github/hls/cases.json").canonicalFile.readText())

    private fun each(kind: String, f: (JSONObject) -> Unit): Int {
        val a = (0 until cases.length()).map { cases.getJSONObject(it) }.filter { it.getString("kind") == kind }
        a.forEach(f)
        return a.size
    }
    private fun JSONObject.str(k: String) = if (!has(k) || isNull(k)) null else getString(k)
    private fun media(body: String) = Hls.parseMedia("#EXTM3U\n$body\n#EXT-X-ENDLIST\n", base)
    private fun master(body: String) = Hls.parseMaster("#EXTM3U\n$body\n", base)

    @Test fun masterCasesSameAsScript() {
        val n = each("master") { c ->
            val want = c.getJSONArray("expect")
            val got = Hls.parseMaster(c.getString("text"), c.getString("base"))
            assertEquals(c.getString("name"),
                (0 until want.length()).map { want.getJSONObject(it) }.map { listOf(it.getString("url"), it.getInt("height"), it.getLong("bw"), it.str("audio")) },
                got.variants.sortedBy { it.height }.map { listOf(it.url, it.height, it.bw, it.audio) })
            assertEquals(c.getString("name"), if (want.length() == 0) "HLS_EMPTY" else null, got.problem)
        }
        assertTrue(n >= 13)
    }

    @Test fun mediaCasesSameAsScript() {
        val n = each("media") { c ->
            val e = c.getJSONObject("expect")
            val got = Hls.parseMedia(c.getString("text"), c.getString("base"))
            val name = c.getString("name")
            assertEquals(name, e.getJSONArray("segs").let { a -> (0 until a.length()).map { a.getString(it) } }, got.segments.map { it.part.url })
            assertEquals(name, e.getDouble("dur"), got.seconds, 0.0001)
            assertEquals(name, e.str("init"), got.init?.url)
            assertEquals(name, e.getBoolean("encrypted"), got.encrypted)
            assertEquals(name, e.getBoolean("byterange"), got.byterange)
            // ended＝有沒有 #EXT-X-ENDLIST。原生端沒有這個欄位：沒加密的清單，「沒結束」要回 HLS_LIVE
            if (!e.getBoolean("encrypted")) assertEquals(name, !e.getBoolean("ended"), got.problem == "HLS_LIVE")
        }
        assertTrue(n >= 6)
    }

    /** 任何加密都要停；方式沒寫、看不懂、網址裡夾 METHOD=NONE 都不能騙過 */
    @Test fun encryptedAlwaysStops() {
        for (k in listOf("METHOD=AES-128,URI=\"k\"", "METHOD=SAMPLE-AES,URI=\"skd://x\",KEYFORMAT=\"com.apple.streamingkeydelivery\"",
            "METHOD=SAMPLE-AES-CTR,URI=\"data:,x\",KEYFORMAT=\"urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed\"",
            "URI=\"k\"", "", "METHOD=NONEX", "METHOD=none", "METHOD=AES-128,URI=\"k?METHOD=NONE\"", "URI=\"k,METHOD=NONE\"")) {
            assertEquals(k, "HLS_ENCRYPTED", media("#EXT-X-KEY:$k\n#EXTINF:4,\n0.ts").problem)
            assertEquals(k, "HLS_ENCRYPTED", master("#EXT-X-SESSION-KEY:$k\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1x720\nv.m3u8").problem)
        }
        // 前面沒加密、中途才加密，或加密後又換回 NONE
        assertEquals("HLS_ENCRYPTED", media("#EXTINF:4,\n0.ts\n#EXT-X-KEY:METHOD=AES-128,URI=\"k\"\n#EXTINF:4,\n1.ts\n#EXT-X-KEY:METHOD=NONE\n#EXTINF:4,\n2.ts").problem)
        assertNull(media("#EXT-X-KEY:METHOD=NONE\n#EXTINF:4,\n0.ts").problem)
    }

    /** 會合成出少一段或錯亂影片的清單都要停 */
    @Test fun incompleteListsStop() {
        val seg = "#EXTINF:4,\n0.ts"
        assertNull(media(seg).problem)
        assertEquals("HLS_LIVE", Hls.parseMedia("#EXTM3U\n$seg\n", base).problem)
        assertEquals("HLS_EMPTY", media("").problem)
        assertEquals("HLS_NOT_PLAYLIST", Hls.parseMedia("<html>403</html>", base).problem)
        assertEquals("HLS_NOT_PLAYLIST", Hls.parseMaster("<html>403</html>", base).problem)
        assertEquals("HLS_BAD_URL", media("$seg\n#EXTINF:4,\nhttp://[bad").problem)
        assertEquals("HLS_GAP", media("$seg\n#EXT-X-GAP\n#EXTINF:4,\n1.ts").problem)
        assertEquals("HLS_UNSUPPORTED", media("#EXT-X-I-FRAMES-ONLY\n$seg").problem)
        assertEquals("HLS_TOO_LONG", media("#EXTINF:1,\na.ts\n".repeat(Hls.MAX_SEGMENTS + 1)).problem)
    }

    @Test fun initMustBeTheSameForWholeVideo() {
        val a = "#EXT-X-MAP:URI=\"a.mp4\""
        assertNull(media("$a\n#EXTINF:4,\n0.m4s\n$a\n#EXTINF:4,\n1.m4s").problem)
        assertEquals("HLS_MULTI_INIT", media("$a\n#EXTINF:4,\n0.m4s\n#EXT-X-MAP:URI=\"b.mp4\"\n#EXTINF:4,\n1.m4s").problem)
        assertEquals("HLS_MULTI_INIT", media("#EXTINF:4,\n0.m4s\n$a\n#EXTINF:4,\n1.m4s").problem)
        assertEquals("HLS_BAD_INIT", media("#EXT-X-MAP:BYTERANGE=\"10@0\"\n#EXTINF:4,\n0.m4s").problem)
        assertEquals(Hls.Part("https://cdn.example.com/v/x/all.mp4", 0, 800), media("#EXT-X-MAP:URI=\"all.mp4\",BYTERANGE=\"800@0\"\n#EXTINF:4,\n0.m4s").init)
    }

    @Test fun byteRanges() {
        val m = media("#EXTINF:4,\n#EXT-X-BYTERANGE:1000@50\nall.ts\n#EXTINF:4,\n#EXT-X-BYTERANGE:300\nall.ts\n#EXTINF:4,\n1.ts")
        assertNull(m.problem)
        assertEquals(listOf(50L to 1000L, 1050L to 300L, -1L to -1L), m.segments.map { it.part.offset to it.part.length })
        for (r in listOf("300", "0@0", "-5@0", "5@-1", "x@0", "5@x", "1@2@3", "", "9223372036854775807@1"))
            assertEquals(r, "HLS_BAD_RANGE", media("#EXTINF:4,\n#EXT-X-BYTERANGE:$r\nall.ts").problem)
        // 沒寫起點但上一段是別的檔
        assertEquals("HLS_BAD_RANGE", media("#EXTINF:4,\n#EXT-X-BYTERANGE:9@0\na.ts\n#EXTINF:4,\n#EXT-X-BYTERANGE:9\nb.ts").problem)
    }

    @Test fun segmentTimesAndJumps() {
        val m = media("#EXT-X-DISCONTINUITY-SEQUENCE:3\n#EXTINF:4.004,標題\n0.ts\n#EXT-X-DISCONTINUITY\n#EXTINF:3,\n1.ts\n#EXTINF:2,\n2.ts")
        assertEquals(listOf(4.004 to false, 3.0 to true, 2.0 to false), m.segments.map { it.seconds to it.jump })
    }

    @Test fun codecsKeptAndQuotedTextIsNotAnAttribute() {
        val v = master("#EXT-X-STREAM-INF:NAME=\"x,BANDWIDTH=9\",BANDWIDTH=5,RESOLUTION=1280x720,CODECS=\"av01.0.05M.08,mp4a.40.2\"\nv.m3u8").variants.single()
        assertEquals(5L, v.bw)
        assertEquals("av01.0.05M.08,mp4a.40.2", v.codecs)
    }

    /** 結果跟瀏覽器的 new URL(相對, 基準) 一樣 */
    @Test fun relativeUrls() {
        val b = "https://cdn.example.com/v/123/master.m3u8?t=1"
        for ((ref, want) in listOf(
            "../a/240.m3u8" to "https://cdn.example.com/v/a/240.m3u8",
            "//CDN2.example.com/360.m3u8" to "https://cdn2.example.com/360.m3u8",
            "?q=480" to "https://cdn.example.com/v/123/master.m3u8?q=480",
            "./b/../720.m3u8?u=/../x" to "https://cdn.example.com/v/123/720.m3u8?u=/../x",
            "/r.m3u8" to "https://cdn.example.com/r.m3u8",
            "../../../../x.ts" to "https://cdn.example.com/x.ts",
        )) assertEquals(ref, want, Hls.resolve(ref, b))
    }

    @Test fun listAddress() {
        for (u in listOf("https://a.com/x/hls-1080p.m3u8?e=1", "https://a.com/720p.av1.mp4.m3u8", "https://a.com/I.M3U8#t")) assertTrue(u, Hls.isList(u))
        for (u in listOf(null, "https://a.com/v.mp4", "https://a.com/v.mp4?u=x.m3u8", "https://a.com/v.mp4#x.m3u8", "https://a.com/m3u8")) assertTrue("$u", !Hls.isList(u))
    }

    @Test fun onlyHttpUrls() {
        for (u in listOf("file:///etc/passwd", "content://x/y", "data:,x", "javascript:1", "https://a@b.com/x", "https:/x", "a\\b.ts", "https://[::1]/x", "https://中文.com/x", ""))
            assertNull(u, Hls.resolve(u, base))
        assertEquals("https://cdn.example.com/v/x/index.m3u8?t=1", Hls.resolve("?t=1", base))
        assertEquals("https://cdn.example.com/v/x/a%20b%E4%B8%AD|.ts", Hls.resolve("a b中|.ts", base))
    }
}
