package io.github.dadanny1122.videohelper

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** P7-1b：算法跟電腦版（vh_link.py）用同一份固定答案 docs/link/vectors.json（工作目錄＝android/app） */
class PcLinkTest {
    private val v = JSONObject(File(System.getProperty("user.dir"), "../../docs/link/vectors.json").canonicalFile.readText())

    @Test fun sameAsDesktop() {
        assertEquals(v.getString("commit"), PcProto.commit(v.getString("phone_fp"), v.getString("phone_nonce")))
        assertEquals(v.getString("code"), PcProto.code(v.getString("server_fp"), v.getString("phone_fp"), v.getString("phone_nonce"), v.getString("server_nonce")))
        assertEquals(v.getString("find_tag"), PcProto.findTag(v.getString("server_fp"), v.getString("find_nonce")))
        assertEquals(v.getString("signed_text"), String(PcProto.signedText(v.getString("server_fp"), v.getString("method"), v.getString("path"),
            v.getLong("time"), v.getString("find_nonce"), v.getString("body").toByteArray())))
    }

    @Test fun codeChangesWithEveryInput() {
        val a = listOf(v.getString("server_fp"), v.getString("phone_fp"), v.getString("phone_nonce"), v.getString("server_nonce"))
        val base = PcProto.code(a[0], a[1], a[2], a[3])
        assertTrue(Regex("\\d{6}").matches(base))
        for (i in a.indices) {
            val b = a.toMutableList().also { it[i] = it[i].reversed() }
            assertFalse("第 $i 個", base == PcProto.code(b[0], b[1], b[2], b[3]))
        }
    }

    @Test fun randomValuesHaveTheRightShape() {
        assertTrue(Regex("[0-9a-f]{32}").matches(PcProto.randomHex()))
        assertTrue(Regex("[A-Za-z0-9_-]{22}").matches(PcProto.nonce()))
        assertEquals(200, List(200) { PcProto.nonce() }.toSet().size)
    }

    @Test fun onlyHomeAddresses() {
        for (ip in listOf("192.168.0.1", "10.0.2.2", "172.16.0.1", "172.31.255.254")) assertTrue(ip, PcProto.isLan(ip))
        for (ip in listOf("8.8.8.8", "172.32.0.1", "172.15.0.1", "100.64.0.1", "169.254.169.254", "127.0.0.1", "192.168.1", "0xc0.168.1.1", "192.168.01.1", "::1",
            "::ffff:192.168.1.1", "example.com", "")) assertFalse(ip, PcProto.isLan(ip))
        assertEquals("192.168.1.5" to 47341, PcProto.address(" 192.168.1.5 "))
        assertEquals("10.0.0.2" to 47345, PcProto.address("10.0.0.2:47345"))
        for (s in listOf("192.168.1.5:80", "192.168.1.5:", "192.168.1.5:47341:1", "https://192.168.1.5", "8.8.8.8", "")) assertNull(s, PcProto.address(s))
    }

    @Test fun titleAndQuality() {
        assertEquals("好片" to 720, PcProto.titleOf("好片_720p.mp4"))
        assertEquals("a_b" to 1080, PcProto.titleOf("a_b_1080p.mp4"))
        assertEquals("沒有畫質" to null, PcProto.titleOf("沒有畫質.mp4"))
        assertEquals("_720p" to null, PcProto.titleOf("_720p.mp4"))
    }

    @Test fun pcNameCannotFoolTheScreen() {
        assertEquals("我的電腦cod", PcFinder.cleanName("我的\u202E電腦\ncod\u0000"))
        assertEquals("電腦", PcFinder.cleanName(" \u200F "))
        assertEquals(40, PcFinder.cleanName("x".repeat(99)).length)
    }

    @Test fun texts() {
        assertEquals("（讀取中的影片）", PcText.title("https://www.pornhub.com/x"))
        assertEquals("測試片", PcText.title("測試片"))
        assertEquals("下載中 42%" to 425, PcText.row("running", 42.5, ""))
        assertEquals("需要處理：影片位址過期了" to null, PcText.row("action", 10.0, " 影片位址過期了 "))
        assertEquals("✅ 完成，存在電腦裡" to null, PcText.row("done", 100.0, ""))
        assertEquals("⚠ 完成，但可能缺一段" to null, PcText.row("done", 100.0, " 完成，但可能缺一段 "))
        assertNull(PcText.row("以後才有的狀態", 0.0, "").second)
        assertEquals(1000, PcText.row("running", 999.0, "").second)
        assertEquals(0, PcText.row("running", Double.NaN, "").second)
        for (c in listOf("CONNECT", "PIN", "NOT_PAIRED", "NOT_PAIRING", "NET_HOST", "NET_OTHER_SITE", "CLOCK", "BAD_ADDRESS", "DISK_ERROR")) assertFalse(c, PcText.error(PcError(c)).contains(c))
        assertTrue(PcText.error(PcError("RATE_LIMITED", 7)).contains("7 秒"))
        assertTrue(PcText.error(PcError("NEW_CODE")).contains("NEW_CODE"))
    }
}
