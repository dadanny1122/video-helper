package io.github.dadanny1122.videohelper

import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import android.os.Bundle
import android.provider.MediaStore
import java.io.File
import java.io.OutputStream

/** 正式版的 [Shelf]：MediaStore 的「下載/VideoHelper」（P3-4） */
class MediaShelf(c: Context) : Shelf {
    companion object {
        const val DIR = "Download/VideoHelper"
        private val live = HashSet<String>()

        /** 沒有正在存的檔案才執行 f（App 啟動時清半成品用，免得清掉背景正在存的） */
        fun ifIdle(f: () -> Unit) = synchronized(live) { if (live.isEmpty()) f() }

        /** 影像軌、時長；讀不懂會丟例外 */
        fun probe(f: File): MediaInfo {
            val x = MediaExtractor()
            try {
                x.setDataSource(f.path)
                val tracks = (0 until x.trackCount).map(x::getTrackFormat)
                val v = tracks.firstOrNull { it.getString(MediaFormat.KEY_MIME)?.startsWith("video/") == true }
                fun int(k: String) = v?.takeIf { it.containsKey(k) }?.getInteger(k) ?: 0
                return MediaInfo(v != null,
                    tracks.maxOfOrNull { if (it.containsKey(MediaFormat.KEY_DURATION)) it.getLong(MediaFormat.KEY_DURATION) else 0L } ?: 0L,
                    int(MediaFormat.KEY_WIDTH), int(MediaFormat.KEY_HEIGHT))
            } finally { x.release() }
        }
    }

    private val cr = c.applicationContext.contentResolver

    override fun create(name: String): String = synchronized(live) {
        val v = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name)          // 同名時系統會自動加 (1)
            put(MediaStore.Downloads.MIME_TYPE, "video/mp4")
            put(MediaStore.Downloads.RELATIVE_PATH, DIR)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        (cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v) ?: error("insert")).toString().also { live += it }
    }

    override fun open(uri: String): OutputStream = cr.openOutputStream(Uri.parse(uri), "w") ?: error("open")

    override fun publish(uri: String) {
        val n = cr.update(Uri.parse(uri), ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
        if (n != 1) error("publish")
    }

    override fun state(uri: String): Shelf.State {
        val q = Bundle().apply {
            putString(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION, "_id=?")
            putStringArray(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, arrayOf(ContentUris.parseId(Uri.parse(uri)).toString()))
            if (android.os.Build.VERSION.SDK_INT >= 30) putInt(MediaStore.QUERY_ARG_MATCH_PENDING, MediaStore.MATCH_INCLUDE)
        }
        @Suppress("DEPRECATION")
        val base = MediaStore.Downloads.EXTERNAL_CONTENT_URI.let { if (android.os.Build.VERSION.SDK_INT >= 30) it else MediaStore.setIncludePending(it) }
        return cr.query(base, arrayOf(MediaStore.Downloads.IS_PENDING), q, null)?.use {
            if (!it.moveToFirst()) Shelf.State.GONE else if (it.getInt(0) == 1) Shelf.State.PENDING else Shelf.State.PUBLISHED
        } ?: Shelf.State.GONE
    }

    override fun remove(uri: String) { cr.delete(Uri.parse(uri), null, null) }
    override fun done(uri: String) { synchronized(live) { live -= uri } }
}
