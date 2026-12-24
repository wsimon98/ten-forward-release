package org.tenforward.radio

import android.content.ContentValues
import android.content.Context
import android.media.MediaScannerConnection
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.OutputStream
import java.util.concurrent.TimeUnit

/** Keep a song on the phone: it lands in Music/Ten Forward, where every music player can find it. */
object Downloads {

    private const val FOLDER = "Ten Forward"

    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .build()

    // ---------------------------------------------------------------- what is on the phone
    private fun entries(): List<Pair<Song, String>> = try {
        val a = org.json.JSONArray(Prefs.downloadsJson.ifEmpty { "[]" })
        (0 until a.length()).mapNotNull { a.optJSONObject(it) }
            .mapNotNull { o -> Song.from(o.optJSONObject("song"))?.let { it to o.optString("uri") } }
    } catch (e: Exception) {
        emptyList()
    }

    @Synchronized
    private fun keepEntries(list: List<Pair<Song, String>>) {
        val a = org.json.JSONArray()
        for ((s, u) in list) a.put(org.json.JSONObject().put("song", s.json()).put("uri", u))
        Prefs.downloadsJson = a.toString()
    }

    @Synchronized
    private fun remember(song: Song, uri: String) = keepEntries(listOf(song to uri) + entries().filter { it.first.id != song.id })

    private fun there(ctx: Context, uri: String): Boolean = try {
        ctx.contentResolver.openFileDescriptor(android.net.Uri.parse(uri), "r")?.use { it.statSize != 0L } ?: false
    } catch (e: Exception) {
        false
    }

    /** Newest first. Songs whose file was deleted in another app drop out. Blocking: it looks at every file. */
    fun list(ctx: Context): List<Song> = entries().filter { there(ctx, it.second) }.map { it.first }

    fun count(): Int = entries().size

    fun has(songId: String): Boolean = entries().any { it.first.id == songId }

    /** The saved file, to play without the computer. Null when it is not on the phone (any more). */
    fun uri(ctx: Context, songId: String): String? = entries().firstOrNull { it.first.id == songId }?.second?.takeIf { there(ctx, it) }

    /** Songs saved by the app before 2.0 were not written down. Find those files again by their title. Blocking. */
    fun adopt(ctx: Context, all: List<Song>) {
        if (Build.VERSION.SDK_INT < 29) return
        val known = entries().map { it.second }.toSet()
        val found = ArrayList<Pair<Song, String>>()
        ctx.contentResolver.query(
            MediaStore.Audio.Media.EXTERNAL_CONTENT_URI,
            arrayOf(MediaStore.Audio.Media._ID, MediaStore.Audio.Media.DISPLAY_NAME),
            MediaStore.Audio.Media.RELATIVE_PATH + " LIKE ?", arrayOf("%$FOLDER%"), null,
        )?.use { c ->
            while (c.moveToNext()) {
                val uri = android.content.ContentUris.withAppendedId(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, c.getLong(0)).toString()
                if (uri in known) continue
                val title = (c.getString(1) ?: continue).substringBeforeLast('.')
                // two songs can share a title; then it is not certain which one the file is, so leave it be
                all.filter { clean(it.title) == title }.singleOrNull()?.let { found.add(it to uri) }
            }
        }
        if (found.isEmpty()) return
        val have = entries()
        val ids = have.map { it.first.id }.toSet()
        keepEntries(have + found.filter { it.first.id !in ids }.distinctBy { it.first.id })
    }

    /** Blocking: call it from a background thread. Returns where the file landed. */
    fun save(ctx: Context, song: Song): String {
        val ext = song.path.substringAfterLast('.', "mp3").lowercase().take(4).ifEmpty { "mp3" }
        val name = clean(song.title) + "." + ext
        val mime = if (ext == "wav") "audio/wav" else "audio/mpeg"
        val b = Request.Builder().url(Api.mediaUrl(song))
        if (Prefs.token.isNotEmpty()) b.header("Authorization", "Bearer ${Prefs.token}")
        client.newCall(b.build()).execute().use { r ->
            if (!r.isSuccessful) throw Exception("the computer said ${r.code}")
            val body = r.body ?: throw Exception("nothing came back")
            return if (Build.VERSION.SDK_INT >= 29) intoMediaStore(ctx, song, name, mime, body.byteStream())
            else intoMusicFolder(ctx, song, name, body.byteStream())
        }
    }

    /** Android 10 and up: the music library owns the file, no storage permission needed. */
    private fun intoMediaStore(ctx: Context, song: Song, name: String, mime: String, input: java.io.InputStream): String {
        val values = ContentValues().apply {
            put(MediaStore.Audio.Media.DISPLAY_NAME, name)
            put(MediaStore.Audio.Media.MIME_TYPE, mime)
            put(MediaStore.Audio.Media.RELATIVE_PATH, Environment.DIRECTORY_MUSIC + "/" + FOLDER)
            put(MediaStore.Audio.Media.IS_PENDING, 1)
        }
        val resolver = ctx.contentResolver
        val uri = resolver.insert(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, values)
            ?: throw Exception("the music folder would not take it")
        try {
            resolver.openOutputStream(uri).use { out ->
                copy(input, out ?: throw Exception("could not write the file"))
            }
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw e
        }
        values.clear()
        values.put(MediaStore.Audio.Media.IS_PENDING, 0)
        resolver.update(uri, values, null, null)
        remember(song, uri.toString())
        return "Music/$FOLDER/$name"
    }

    /** Android 8 and 9: a plain file, then tell the music library it is there. */
    private fun intoMusicFolder(ctx: Context, song: Song, name: String, input: java.io.InputStream): String {
        @Suppress("DEPRECATION")
        val dir = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MUSIC), FOLDER)
        dir.mkdirs()
        val file = File(dir, name)
        file.outputStream().use { out -> copy(input, out) }
        remember(song, android.net.Uri.fromFile(file).toString())
        MediaScannerConnection.scanFile(ctx, arrayOf(file.absolutePath), null, null)
        return "Music/$FOLDER/$name"
    }

    private fun copy(input: java.io.InputStream, out: OutputStream) {
        val buf = ByteArray(64 * 1024)
        while (true) {
            val n = input.read(buf)
            if (n < 0) break
            out.write(buf, 0, n)
        }
        out.flush()
    }

    private fun clean(title: String): String {
        val t = title.trim().replace(Regex("[\\\\/:*?\"<>|]"), " ").replace(Regex("\\s+"), " ").trim()
        return (if (t.isEmpty()) "10FWD song" else t).take(80)
    }
}
