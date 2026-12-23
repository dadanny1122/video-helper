package io.github.dadanny1122.videohelper

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import java.io.File

/** 存取工作的最小介面：正式版是 [SqliteJobTable]，JUnit 用記憶體版（JUnit 跑不了 Android 的 SQLite） */
interface JobTable {
    fun all(): List<DownloadJob>
    fun get(id: String): DownloadJob?
    fun put(job: DownloadJob)
    fun delete(id: String)
}

/**
 * 下載工作資料庫（P3-1b，docs/mobile/09 §6.2）。這一期只負責「記住」，不連網、還沒接下載按鈕。
 * 資料庫和 .part 都在 App 私有、不備份的資料夾（noBackupFilesDir）。不存 Cookie。
 */
class DownloadStore(private val table: JobTable, private val partDir: File, private val now: () -> Long = System::currentTimeMillis) {
    companion object {
        @Volatile private var instance: DownloadStore? = null

        /** 整個程序共用一個；恢復只在第一次建立時做 → 每次程序啟動剛好一次，重開畫面不會誤標還在跑的下載。不要在主執行緒呼叫 */
        fun get(c: Context): DownloadStore = instance ?: synchronized(this) {
            instance ?: run {
                val dir = c.applicationContext.noBackupFilesDir
                DownloadStore(SqliteJobTable(c.applicationContext, File(dir, SqliteJobTable.FILE)), File(dir, "parts"))
                    .also { it.recover(); instance = it }
            }
        }
    }

    /** 這次程序啟動時才發現中斷的工作（給 P3-3 跟系統排程核對） */
    @Volatile var cutAtStart: List<String> = emptyList()
        private set

    fun partFile(job: DownloadJob) = File(partDir, job.partName)
    fun hlsDir(job: DownloadJob) = File(partDir, job.hlsName)

    /** 實際已下載多少：.part，或切片影片已經下載完整的片段 */
    private fun have(job: DownloadJob): Long = partFile(job).length().takeIf { it > 0 }
        ?: hlsDir(job).listFiles()?.filter { it.name.endsWith(HlsDownloadFiles.DONE) }?.sumOf { it.length() } ?: 0

    @Synchronized fun all(): List<DownloadJob> = table.all()
    @Synchronized fun get(id: String): DownloadJob? = table.get(id)

    /** 已通過 DownloadPolicy 檢查、使用者也按了「下載」才呼叫；編號不對或重複回 null */
    @Synchronized
    fun create(req: DownloadPolicy.Request, site: String): DownloadJob? {
        if (!JobRules.idOk(req.id) || table.get(req.id) != null) return null
        val t = now()
        return DownloadJob(req.id, req.name, site, req.url, req.pageUrl, JobState.QUEUED, StopReason.NONE, 0, req.size, null, null, t, t)
            .also(table::put)
    }

    /** 換狀態；找不到工作或不合理的跳轉回 null，資料不變 */
    @Synchronized
    fun move(id: String, to: JobState, reason: StopReason = StopReason.NONE): DownloadJob? =
        table.get(id)?.let { JobRules.move(it, to, reason, now()) }?.also(table::put)

    /** 下載中才更新進度（約每 1 MB 一次） */
    @Synchronized
    fun progress(id: String, bytes: Long, total: Long?, etag: String?, lastModified: String?): DownloadJob? {
        val j = table.get(id) ?: return null
        if (j.state != JobState.RUNNING || bytes < 0 || (total != null && bytes > total)) return null
        return j.copy(bytes = bytes, total = total, etag = etag, lastModified = lastModified, updatedAt = now()).also(table::put)
    }

    /** 存檔的位置和指紋；只有「驗證中」可以寫 */
    @Synchronized
    fun saved(id: String, uri: String, sha256: String?): DownloadJob? =
        table.get(id)?.takeIf { it.state == JobState.VERIFYING }?.copy(savedUri = uri, sha256 = sha256, updatedAt = now())?.also(table::put)

    /** 取消：刪掉整筆紀錄、.part 和片段 */
    @Synchronized
    fun cancel(id: String): Boolean {
        val j = table.get(id) ?: return false
        table.delete(id)
        hlsDir(j).deleteRecursively()
        partFile(j).delete()            // 這裡沒刪成，下次啟動會當成沒人用的 .part 清掉
        return true
    }

    /** 程序啟動時做一次：中斷的標成可重試、清過期的、清沒人用的 .part 和片段 */
    @Synchronized
    fun recover() {
        val t = now()
        val cut = ArrayList<String>()
        table.all().forEach { j ->
            if (JobRules.expired(j, t)) table.delete(j.id)
            else JobRules.recover(j, have(j), t)?.let { table.put(it); cut += it.id }
        }
        cutAtStart = cut
        val keep = table.all().filter { it.state != JobState.DONE }.flatMap { listOf(it.partName, it.hlsName) }.toSet()
        partDir.listFiles()?.forEach {
            if (it.name in keep) return@forEach
            if (it.isFile && it.name.endsWith(".part")) it.delete()
            if (it.isDirectory && it.name.endsWith(".hls")) it.deleteRecursively()
        }
    }
}

/** 片段資料夾裡的檔名：下載完整才會改成這個結尾，所以看到就是可以用的 */
object HlsDownloadFiles { const val DONE = ".seg" }

/** 資料庫欄位的規則（P5-5）。不碰 Android API，JUnit 直接測 */
object JobColumns {
    data class Col(val name: String, val notNull: Boolean, val hasDefault: Boolean)

    val NAMES = setOf("id", "name", "site", "url", "page_url", "state", "reason", "bytes", "total", "etag", "last_modified", "created_at", "updated_at", "saved_uri", "sha256")

    /** 比較新的 App 留下的資料表，這一版能不能照用：我們要的欄位都在，多出來的欄位不填也能寫入 */
    fun usable(have: List<Col>): Boolean =
        have.map { it.name }.containsAll(NAMES) && have.none { it.name !in NAMES && it.notNull && !it.hasDefault }
}

/**
 * 改資料表的規則（P5-5，docs/mobile/14 §4）：只加「可以空白」的欄位，用 [addColumn]；不改名、不刪、不改意思。
 * 這樣退回舊程式時清單還能用，之後再升級也不會因為欄位已經在而出錯。
 */
class SqliteJobTable(c: Context, file: File) : JobTable {
    companion object {
        const val FILE = "downloads.db"
        private const val TABLE = "jobs"
        private const val CREATE = "CREATE TABLE jobs (id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, site TEXT NOT NULL, " +
            "url TEXT, page_url TEXT, state TEXT NOT NULL, reason TEXT NOT NULL, bytes INTEGER NOT NULL, total INTEGER, " +
            "etag TEXT, last_modified TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, saved_uri TEXT, sha256 TEXT)"
    }

    private val helper = object : SQLiteOpenHelper(c, file.path, null, 2) {
        // 清掉的網址不要留在檔案裡：刪除的內容用 0 蓋掉（PRAGMA 會回傳值，要用 rawQuery）
        override fun onConfigure(db: SQLiteDatabase) { db.rawQuery("PRAGMA secure_delete=ON", null).use { it.moveToFirst() } }
        override fun onCreate(db: SQLiteDatabase) = db.execSQL(CREATE)
        override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
            if (oldVersion < 2) { addColumn(db, "saved_uri", "TEXT"); addColumn(db, "sha256", "TEXT") }   // P3-4
        }
        /** 退回舊程式（P5-5）：預設會丟例外，下載清單就打不開。能照用就照用，不能才重建（只少掉清單，影片都還在） */
        override fun onDowngrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
            if (JobColumns.usable(columns(db))) return
            db.execSQL("DROP TABLE IF EXISTS jobs")
            db.execSQL(CREATE)
        }
    }.apply { setWriteAheadLoggingEnabled(false) }      // WAL 檔會留下舊內容

    private fun columns(db: SQLiteDatabase): List<JobColumns.Col> = db.rawQuery("PRAGMA table_info(jobs)", null).use { c ->
        val out = ArrayList<JobColumns.Col>()
        while (c.moveToNext()) out += JobColumns.Col(c.getString(c.getColumnIndexOrThrow("name")), c.getInt(c.getColumnIndexOrThrow("notnull")) != 0, !c.isNull(c.getColumnIndexOrThrow("dflt_value")))
        out
    }

    private fun addColumn(db: SQLiteDatabase, name: String, type: String) {
        if (columns(db).none { it.name == name }) db.execSQL("ALTER TABLE jobs ADD COLUMN $name $type")
    }

    override fun all(): List<DownloadJob> = query(null, null)
    override fun get(id: String): DownloadJob? = query("id=?", arrayOf(id)).firstOrNull()

    override fun put(job: DownloadJob) {
        val v = ContentValues().apply {
            put("id", job.id); put("name", job.name); put("site", job.site); put("url", job.url); put("page_url", job.pageUrl)
            put("state", job.state.code); put("reason", job.reason.code); put("bytes", job.bytes); put("total", job.total)
            put("etag", job.etag); put("last_modified", job.lastModified); put("created_at", job.createdAt); put("updated_at", job.updatedAt)
            put("saved_uri", job.savedUri); put("sha256", job.sha256)
        }
        val db = helper.writableDatabase
        if (db.update(TABLE, v, "id=?", arrayOf(job.id)) == 0) db.insertOrThrow(TABLE, null, v)
    }

    override fun delete(id: String) { helper.writableDatabase.delete(TABLE, "id=?", arrayOf(id)) }

    private fun query(where: String?, args: Array<String>?): List<DownloadJob> =
        helper.writableDatabase.query(TABLE, null, where, args, null, null, "created_at, id").use { c ->
            val out = ArrayList<DownloadJob>()
            while (c.moveToNext()) out.add(row(c))
            out
        }

    private fun row(c: Cursor): DownloadJob {
        fun i(k: String) = c.getColumnIndexOrThrow(k)
        fun s(k: String) = c.getString(i(k))
        fun sn(k: String) = if (c.isNull(i(k))) null else c.getString(i(k))
        fun l(k: String) = c.getLong(i(k))
        return DownloadJob(s("id"), s("name"), s("site"), sn("url"), sn("page_url"),
            JobState.of(s("state")) ?: JobState.INTERRUPTED, StopReason.of(s("reason")) ?: StopReason.PROCESS_DIED,
            l("bytes"), if (c.isNull(i("total"))) null else l("total"), sn("etag"), sn("last_modified"), l("created_at"), l("updated_at"), sn("saved_uri"), sn("sha256"))
    }
}
