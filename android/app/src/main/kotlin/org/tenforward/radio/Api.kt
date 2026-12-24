package org.tenforward.radio

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/**
 * Everything the app says to Ten Forward. Two addresses are typed in by hand (home wifi and Tailscale);
 * `resolve` asks each one "are you there" with a short timeout and keeps the first that answers.
 * Every call is blocking: they are made from a background thread.
 */
object Api {
    class AuthNeeded : Exception("somebody has to sign in")
    class Unreachable : Exception("cannot reach 10FWD")
    /** A 404 the caller asked to hear about: the server is older than the call (see loraCatalog). */
    class NotFound : Exception("not on this server")
    /** A writing call (Make a song) that ran past its several minutes. The server may still finish it. */
    class TimedOut : Exception("10FWD took too long to answer")

    private val client = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(25, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    /** The writer takes half a minute to build a channel, and longer when the radio is planning a song. */
    private val patient = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(200, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    /** Make a song: the channel's writer can take several minutes (the LLM writes, reviews and rewrites the words). */
    private val writer = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(600, TimeUnit.SECONDS)
        .writeTimeout(60, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    private val prober = OkHttpClient.Builder()
        .connectTimeout(1500, TimeUnit.MILLISECONDS)
        .readTimeout(1500, TimeUnit.MILLISECONDS)
        .build()

    private val JSON = "application/json; charset=utf-8".toMediaType()

    @Volatile var base: String? = null
    @Volatile var via: String = ""            // "wifi" or "away"
    @Volatile var serverVersion: String = ""
    @Volatile var loginRequired: Boolean = false

    fun clean(url: String): String {
        var u = url.trim().trimEnd('/')
        if (u.isEmpty()) return ""
        if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://$u"
        return u
    }

    /** GET /api/hello on one address, quickly. Null when it is not Ten Forward or does not answer. */
    fun hello(url: String): JSONObject? {
        val u = clean(url)
        if (u.isEmpty()) return null
        return try {
            prober.newCall(Request.Builder().url("$u/api/hello").build()).execute().use { r ->
                if (!r.isSuccessful) return null
                val body = r.body?.string() ?: return null
                val j = JSONObject(body)
                if (j.optString("app") == "Ten Forward") j else null
            }
        } catch (e: Exception) {
            null
        }
    }

    /** Home address first, then the one that works from anywhere. */
    fun resolve(force: Boolean = false): String? {
        if (!force && base != null) return base
        for ((label, url) in listOf("wifi" to Prefs.lanUrl, "away" to Prefs.tailUrl)) {
            val j = hello(url) ?: continue
            base = clean(url)
            via = label
            serverVersion = j.optString("version")
            loginRequired = j.optBoolean("login_required", false)
            return base
        }
        base = null
        via = ""
        return null
    }

    private fun call(path: String, post: Boolean = false, json: String? = null, slow: Boolean = false, body: okhttp3.RequestBody? = null,
                     quiet404: Boolean = false, writing: Boolean = false): String {
        val root = base ?: throw Unreachable()
        val b = Request.Builder().url(root + path)
        if (Prefs.token.isNotEmpty()) b.header("Authorization", "Bearer ${Prefs.token}")
        if (body != null) b.post(body)
        else if (post) b.post((json ?: "{}").toRequestBody(JSON))
        try {
            (if (writing) writer else if (slow) patient else client).newCall(b.build()).execute().use { r ->
                val text = r.body?.string() ?: ""
                if (r.code == 401 && !path.startsWith("/api/auth/")) {
                    Prefs.token = ""
                    throw AuthNeeded()
                }
                if (r.code == 404 && quiet404) throw NotFound()   // expected from an older server: not a problem to log
                if (!r.isSuccessful) {
                    val why = detail(text) ?: "server said ${r.code}"
                    noteFailure(path, why, null)
                    throw Exception(why)
                }
                return text
            }
        } catch (e: java.io.IOException) {
            if (writing && e is java.net.SocketTimeoutException) {
                // the computer is there, only slow: keep the address, say what happened
                noteFailure(path, "no answer within the writer's time", e)
                throw TimedOut()
            }
            base = null
            noteFailure(path, "could not reach 10FWD", e)
            throw Unreachable()
        }
    }

    private fun callDelete(path: String): String {
        val root = base ?: throw Unreachable()
        val b = Request.Builder().url(root + path).delete()
        if (Prefs.token.isNotEmpty()) b.header("Authorization", "Bearer ${Prefs.token}")
        try {
            client.newCall(b.build()).execute().use { r ->
                val text = r.body?.string() ?: ""
                if (r.code == 401) {
                    Prefs.token = ""
                    throw AuthNeeded()
                }
                if (!r.isSuccessful) {
                    val why = detail(text) ?: "server said ${r.code}"
                    noteFailure(path, why, null)
                    throw Exception(why)
                }
                return text
            }
        } catch (e: java.io.IOException) {
            base = null
            noteFailure(path, "could not reach 10FWD", e)
            throw Unreachable()
        }
    }

    /** Write it down for Settings → Problems. The log endpoint itself is left out, or a failure to report
     *  a problem would report a problem. */
    private fun noteFailure(path: String, why: String, e: Exception?) {
        if (path.startsWith("/api/client/log")) return
        ErrorLog.note("server", "$path — $why", e)
    }

    private fun detail(text: String): String? = try {
        JSONObject(text).optString("detail").ifEmpty { null }
    } catch (e: Exception) {
        null
    }

    fun login(name: String, password: String?, device: String): String {
        val root = base ?: throw Unreachable()
        val j = JSONObject().put("name", name).put("device", device)
        if (!password.isNullOrEmpty()) j.put("password", password)
        val b = Request.Builder().url("$root/api/auth/login").post(j.toString().toRequestBody(JSON))
        client.newCall(b.build()).execute().use { r ->
            val text = r.body?.string() ?: ""
            if (!r.isSuccessful) throw Exception(detail(text) ?: "that did not work")
            val token = JSONObject(text).optString("token")
            Prefs.token = token
            Prefs.userName = name
            return token
        }
    }

    fun logout() {
        try {
            if (base != null && Prefs.token.isNotEmpty()) call("/api/auth/logout", true)
        } catch (e: Exception) {
            // signing out locally is what matters
        }
        Prefs.token = ""
        Prefs.userName = ""
    }

    /** Everything the computer is doing, including any channel being filled for the first time. */
    fun status(): JSONObject = JSONObject(call("/api/status"))

    fun stations(): List<Station> {
        val arr = JSONArray(call("/api/stations"))
        val out = ArrayList<Station>(arr.length())
        for (i in 0 until arr.length()) out.add(Station.from(arr.getJSONObject(i)))
        return out
    }

    /** exclude: every song this phone has playing or lined up. Sending only the one playing let the
     *  server hand back the song already loaded ahead, so Next played the same song twice. */
    fun next(stationId: String, exclude: Collection<String> = emptyList()): Song? {
        var path = "/api/radio/next?station=" + URLEncoder.encode(stationId, "UTF-8")
        val ids = exclude.filter { it.isNotEmpty() }.distinct()
        val song = Song.from(JSONObject(call(path + excluding(ids))).optJSONObject("song"))
        // A small channel has nothing left once all of those are ruled out, and then the server
        // ignores the list and may hand back the song on now. Ask again ruling out just that one.
        if (song != null && ids.size > 1 && song.id in ids)
            return Song.from(JSONObject(call(path + excluding(ids.take(1)))).optJSONObject("song"))
        return song
    }

    // ---------------------------------------------------------------- live channels (app 1.10.0)
    /**
     * A live channel at this moment: the song on now, the moment it started by the computer's clock, and the
     * song after it. askedMs is this phone's clock (elapsedRealtime) at the middle of the call, so the two
     * clocks can be set side by side; rttMs says how far that can be trusted.
     */
    data class LiveNow(
        val song: Song?, val next: Song?, val started: Double, val duration: Double,
        val listeners: Int, val serverTime: Double, val askedMs: Long, val rttMs: Long,
    )

    /** Null when the channel is not live, or the computer is older than live channels. */
    fun now(stationId: String): LiveNow? {
        val path = "/api/radio/now?station=" + URLEncoder.encode(stationId, "UTF-8") + "&c=" + URLEncoder.encode(Prefs.phoneId, "UTF-8")
        val t0 = android.os.SystemClock.elapsedRealtime()
        val text = try {
            call(path, quiet404 = true)
        } catch (e: NotFound) {
            return null
        }
        val t1 = android.os.SystemClock.elapsedRealtime()
        val j = JSONObject(text)
        if (!j.optBoolean("live", false)) return null
        return LiveNow(
            song = Song.from(j.optJSONObject("song")),
            next = Song.from(j.optJSONObject("next")),
            started = j.optDouble("started", 0.0),
            duration = j.optDouble("duration", 0.0),
            listeners = j.optInt("listeners", 0),
            serverTime = j.optDouble("server_time", 0.0),
            askedMs = (t0 + t1) / 2,
            rttMs = t1 - t0,
        )
    }

    /** The owner moves a live channel on, for everybody. False when this person is not allowed to. */
    fun liveSkip(stationId: String): Boolean {
        val root = base ?: throw Unreachable()
        val b = Request.Builder().url(root + "/api/radio/" + URLEncoder.encode(stationId, "UTF-8") + "/live/skip").post("{}".toRequestBody(JSON))
        if (Prefs.token.isNotEmpty()) b.header("Authorization", "Bearer ${Prefs.token}")
        try {
            client.newCall(b.build()).execute().use { r ->
                val text = r.body?.string() ?: ""
                if (r.code == 401) {
                    Prefs.token = ""
                    throw AuthNeeded()
                }
                if (r.code == 403) return false
                if (r.code == 404 || r.code == 409) return true    // not live any more: the next ask sorts it out
                if (!r.isSuccessful) throw Exception(detail(text) ?: "server said ${r.code}")
                return true
            }
        } catch (e: java.io.IOException) {
            base = null
            throw Unreachable()
        }
    }

    private fun excluding(ids: List<String>): String =
        if (ids.isEmpty()) "" else "&exclude=" + URLEncoder.encode(ids.joinToString(","), "UTF-8")

    /** Next pressed on the radio. The server counts an early one as a vote against the song (the web
     *  player always did this; the app never did). */
    fun skip(songId: String, atSeconds: Double, durationSeconds: Double) {
        val body = JSONObject().put("at", atSeconds).put("mode", "radio")
        if (durationSeconds > 0) body.put("duration", durationSeconds)
        call("/api/songs/$songId/skip", true, body.toString())
    }

    /** Heard. The channel it was heard ON goes with it, because a song played from Favorites should count
     *  for Favorites and not for the channel the song happens to live on. */
    fun played(songId: String, stationId: String? = null) {
        val body = JSONObject()
        if (!stationId.isNullOrEmpty()) body.put("station", stationId)
        call("/api/songs/$songId/played", true, body.toString())
    }

    /** Hearts or un-hearts; returns the state it ended up in. The server keeps the file for good. */
    fun like(songId: String): Boolean {
        val j = JSONObject(call("/api/songs/$songId/like", true))
        return j.optInt("liked") == 1
    }

    fun log(event: String, songId: String?) {
        try {
            val j = JSONObject().put("event", event).put("source", "android")
            if (songId != null) j.put("song_id", songId)
            call("/api/client/log", true, j.toString())
        } catch (e: Exception) {
            // never let a log line break the music
        }
    }

    /** One problem, written into the server's client log (which keeps two days). True when it landed. */
    fun report(entry: JSONObject): Boolean = try {
        call("/api/client/log", true, entry.toString())
        true
    } catch (e: Exception) {
        false
    }

    // ---------------------------------------------------------------- channels, from the phone
    /** Create or change a channel. The server merges what it is sent into the row it already has. */
    fun saveStation(body: JSONObject): Station = Station.from(JSONObject(call("/api/stations", true, body.toString())))

    /** Plain English in, a whole channel back. Nothing is saved by this: the screen fills itself and the
     *  person presses save, the same as any other channel. */
    /** What the channel's covers choice (artists / genre / years) was read as. */
    fun stationCovers(stationId: String): JSONObject =
        JSONObject(call("/api/stations/" + java.net.URLEncoder.encode(stationId, "UTF-8") + "/covers"))

    fun quickStation(body: JSONObject): JSONObject =JSONObject(call("/api/stations/quick", true, body.toString(), slow = true))

    /**
     * Hum a request: the recording goes up as multipart/form-data and the server answers
     * {job, title, lyrics, style}. The song itself is made later and lands on the request line.
     * Blocking and slow: call it from a background thread.
     */
    fun hum(file: java.io.File, mode: String, topic: String, style: String): JSONObject {
        val form = okhttp3.MultipartBody.Builder().setType(okhttp3.MultipartBody.FORM)
            .addFormDataPart("file", "hum.m4a", file.asRequestBody("audio/mp4".toMediaType()))
            .addFormDataPart("mode", mode)
            .addFormDataPart("topic", topic)
            .addFormDataPart("style", style)
            .build()
        return JSONObject(call("/api/hum", true, slow = true, body = form))
    }

    fun deleteStation(stationId: String) {
        callDelete("/api/stations/" + URLEncoder.encode(stationId, "UTF-8"))
    }

    /** Ask for one more song on a channel now, instead of waiting for the keep-ahead to notice. */
    /**
     * The songs you can pick from on a channel. brief=1 leaves the lyrics behind: a channel with
     * 300 songs is a lot of text to pull down a mobile connection just to draw a list.
     */
    fun songs(stationId: String, limit: Int = 300): List<Song> {
        val path = "/api/songs?limit=" + limit + "&brief=1&station=" + URLEncoder.encode(stationId, "UTF-8")
        val arr = JSONArray(call(path))
        val out = ArrayList<Song>(arr.length())
        for (i in 0 until arr.length()) Song.from(arr.optJSONObject(i))?.let { out.add(it) }
        return out
    }

    /** The hearted songs on a channel (or everywhere, for "all" / Favorites), as the server sends them. */
    fun favoriteSongs(stationId: String?, limit: Int = 300): List<JSONObject> {
        var path = "/api/songs?limit=$limit&brief=1&liked=1&order=played"
        if (!stationId.isNullOrEmpty() && stationId != "all" && stationId != "favorites") path += "&station=" + URLEncoder.encode(stationId, "UTF-8")
        val arr = JSONArray(call(path))
        val out = ArrayList<JSONObject>(arr.length())
        for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { out.add(it) }
        return out
    }

    /** The newest songs on a channel, for the shelf when it has fewer hearted songs than it keeps. */
    fun newestSongs(stationId: String, limit: Int): List<JSONObject> {
        val arr = JSONArray(call("/api/songs?limit=$limit&brief=1&order=new&station=" + URLEncoder.encode(stationId, "UTF-8")))
        val out = ArrayList<JSONObject>(arr.length())
        for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { out.add(it) }
        return out
    }

    /** A song's audio into a file, through a .part file so a cut-off download never looks finished. */
    fun download(song: Song, to: java.io.File) {
        val url = mediaUrl(song)
        if (!url.startsWith("http")) throw Unreachable()
        val part = java.io.File(to.parentFile, to.name + ".part")
        try {
            patient.newCall(Request.Builder().url(url).build()).execute().use { r ->
                if (!r.isSuccessful) throw Exception("server said ${r.code}")
                val body = r.body ?: throw Exception("no audio")
                part.outputStream().use { out -> body.byteStream().copyTo(out) }
            }
            if (!part.renameTo(to)) throw Exception("could not keep the file")
        } catch (e: java.io.IOException) {
            part.delete()
            throw Unreachable()
        } finally {
            if (part.exists() && !to.exists()) part.delete()
        }
    }

    // ---------------------------------------------------------------- the line
    // Songs picked by hand, played before the radio picks anything. It lives on the server, so the
    // phone, the phone's browser and the desk all see one list. This app never keeps its own copy:
    // /api/radio/next hands lined-up songs out first, which is the only reason the radio honours it.

    /** The ids of everything lined up, so a list can show which ones are already in it. */
    fun queueIds(): List<String> = queue().map { it.song.id }

    /** One song in the line, with the handle needed to remove it again. */
    data class Queued(val queueId: String, val song: Song)

    /** The whole line, in order. */
    fun queue(): List<Queued> {
        val arr = JSONObject(call("/api/playqueue")).optJSONArray("queue") ?: return emptyList()
        val out = ArrayList<Queued>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val s = Song.from(o) ?: continue
            out.add(Queued(o.optString("queue_id"), s))
        }
        return out
    }

    /** Take one back out of the line. */
    fun queueDrop(queueId: String) {
        callDelete("/api/playqueue/" + URLEncoder.encode(queueId, "UTF-8"))
    }

    /** Line a song up. Returns how many are now in the line. */
    fun queueAdd(songId: String, next: Boolean = false): Int {
        val body = JSONObject().put("song_id", songId).put("next", next)
        return JSONObject(call("/api/playqueue", true, body.toString())).optInt("count")
    }

    fun queueClear() {
        call("/api/playqueue/clear", true)
    }

    // ---------------------------------------------------------------- the lists and menus of app 2.0
    private fun songList(path: String): List<Song> {
        val arr = JSONArray(call(path))
        val out = ArrayList<Song>(arr.length())
        for (i in 0 until arr.length()) Song.from(arr.optJSONObject(i))?.let { out.add(it) }
        return out
    }

    /** Every song with these words in its title, its lyrics or its sound. */
    fun search(q: String, limit: Int = 300): List<Song> =
        songList("/api/songs?limit=$limit&brief=1&q=" + URLEncoder.encode(q, "UTF-8"))

    fun recentlyPlayed(limit: Int = 50): List<Song> =
        songList("/api/songs?limit=$limit&brief=1&order=played").filter { it.lastPlayed > 0 }

    /** The ids of songs somebody asked for by hand, from the computer's list of finished work. A big answer:
     *  only worth asking for on home wifi. */
    fun askedFor(): List<String> {
        val arr = JSONArray(call("/api/jobs?status=done&limit=300", slow = true))
        val out = ArrayList<String>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            if (o.optJSONObject("params")?.optString("requested_by") != "you" || o.isNull("song_id")) continue
            o.optString("song_id").takeIf { it.isNotEmpty() }?.let { out.add(it) }
        }
        return out
    }

    fun lyrics(songId: String): String {
        val j = JSONObject(call("/api/songs/$songId"))
        return if (j.isNull("lyrics")) "" else j.optString("lyrics")
    }

    /** The server's heart is a switch, so ask again if it went the wrong way (hearted from another screen). */
    fun setLiked(songId: String, want: Boolean): Boolean = if (like(songId) == want) want else like(songId)

    /** Never play this again. The server's ban is a switch too. */
    fun ban(songId: String) {
        fun flip() = JSONObject(call("/api/songs/$songId/ban", true)).optInt("banned") == 1
        if (!flip()) flip()
    }

    /** Another song like this one, on its channel. The writer plans it before it answers, so this can take minutes. */
    fun moreLike(songId: String): String = JSONObject(call("/api/songs/$songId/more", true, writing = true)).optString("title")

    /** Live on or off for a channel, for everybody. Only this field is sent; the rest of the channel stays. */
    fun setLive(stationId: String, on: Boolean): Station =
        saveStation(JSONObject().put("id", stationId).put("live", if (on) 1 else 0))

    fun setMix(stationId: String, mix: Mix): Station =
        saveStation(mix.put(JSONObject().put("id", stationId)))

    /** What a channel with no covers share of its own follows. */
    fun defaultCoverShare(): Double = try {
        JSONObject(call("/api/lyrics/covers", quiet404 = true)).optDouble("default_chance", 0.0).let { if (it.isNaN()) 0.0 else it }
    } catch (e: NotFound) {
        0.0
    }

    /** Who can write a channel's words: (id, name). Empty on a server without the choice. */
    fun writerModels(): List<Pair<String, String>> {
        val arr = try {
            JSONObject(call("/api/writer-models", quiet404 = true)).optJSONArray("models")
        } catch (e: NotFound) {
            null
        } ?: return emptyList()
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }.map { it.optString("id") to it.optString("name", it.optString("id")) }
    }

    data class RealSong(val id: Long, val track: String, val artist: String, val album: String, val seconds: Double)

    /** Real songs to cover, by artist, title or both. */
    fun findRealSongs(q: String): List<RealSong> {
        val arr = JSONArray(call("/api/lyrics/covers/search?q=" + URLEncoder.encode(q, "UTF-8"), slow = true))
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }.map {
            RealSong(it.optLong("id"), it.optString("track"), it.optString("artist"), it.optString("album"), it.optDouble("duration", 0.0))
        }
    }

    /** Sing a real song on this channel: whole, or its chorus with new verses. Answers {job, title}. */
    fun coverSong(stationId: String, realId: Long, newVerses: Boolean): JSONObject =
        JSONObject(call("/api/radio/" + URLEncoder.encode(stationId, "UTF-8") + "/cover", true,
            JSONObject().put("id", realId).put("interpolate", newVerses).toString(), writing = true))

    fun generate(stationId: String) {
        call("/api/radio/" + URLEncoder.encode(stationId, "UTF-8") + "/generate", true)
    }

    // ---------------------------------------------------------------- Make a song (server 1.12)
    /**
     * What a channel would use for one song, queued nowhere: {style, singer, title, lyrics, topic, locked}.
     * Without lyrics it is quick (the sound and the singer); with lyrics the channel's writer writes the words,
     * which takes minutes. style: keep this sound (only the words are wanted). Blocking: background thread only.
     */
    fun plan(stationId: String, singer: String?, lyrics: Boolean, topic: String = "", style: String = ""): JSONObject {
        val body = JSONObject().put("lyrics", lyrics)
        if (!singer.isNullOrEmpty()) body.put("singer", singer)
        if (topic.isNotEmpty()) body.put("topic", topic)
        if (style.isNotEmpty()) body.put("style", style)
        return JSONObject(call("/api/radio/" + URLEncoder.encode(stationId, "UTF-8") + "/plan", true, body.toString(), writing = true))
    }

    /**
     * Queue one song on a channel now (priority 5, requested by you). body: lyrics (sung as given) + title, or
     * write=true + topic (the channel writes them); style (sung verbatim); singer. Answers {jobs, title, style, ...}.
     */
    fun makeSong(stationId: String, body: JSONObject): JSONObject =
        JSONObject(call("/api/radio/" + URLEncoder.encode(stationId, "UTF-8") + "/generate", true, body.toString(), writing = true))

    /** The render line on the computer (GET /api/queue): {running, queued, recent}, each a job view. */
    fun renderLine(): JSONObject = JSONObject(call("/api/queue"))

    /** The theme catalog, names only, for the picker in the channel editor. */
    /** The LoRAs on the computer: (file, name, kind nar/ar/both, default strength). */
    data class Lora(val file: String, val name: String, val kind: String, val scale: Double, val group: String = "", val soundCopy: Boolean = false,
                    val blurb: String = "", val trigger: String = "")
    data class LoraGroup(val name: String, val random: Boolean, val count: Int)
    const val LORA_GROUP = "group:"

    /** 1.7.4: the groups in the server's order (`random` = a channel can take the whole group). */
    fun loraGroups(): List<LoraGroup> {
        val arr = JSONObject(call("/api/loras/groups")).optJSONArray("groups") ?: return emptyList()
        val out = ArrayList<LoraGroup>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            out.add(LoraGroup(o.optString("name"), o.optBoolean("random", true), o.optJSONArray("members")?.length() ?: 0))
        }
        return out
    }

    fun loras(): List<Lora> {
        val arr = JSONArray(call("/api/loras"))
        val out = ArrayList<Lora>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            out.add(Lora(o.optString("file"), o.optString("name", o.optString("file")), o.optString("kind"), o.optDouble("default_scale", 1.0),
                o.optString("group", ""), o.optBoolean("sound_copy", false), o.optString("blurb", ""), o.optString("trigger", "")))
        }
        return out
    }

    // ---------------------------------------------------------------- the LoRA catalog and saved mixes (server 1.8)
    /** One entry per LoRA (not per file), the groups and the saved mixes. An older server has no catalog: then
     *  it is put together from /api/loras the same way the server would, so the channel editor still works. */
    fun loraCatalog(): LoraCatalog {
        val text = try {
            call("/api/loras/catalog", quiet404 = true)
        } catch (e: NotFound) {
            return loraCatalogFromFiles()
        }
        val j = JSONObject(text)
        val entries = ArrayList<LoraEntry>()
        val arr = j.optJSONArray("loras") ?: JSONArray()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val file = o.optString("file")
            if (file.isEmpty()) continue
            val kind = o.optString("kind", "unknown")
            entries.add(LoraEntry(
                file = file,
                family = o.optString("family").ifEmpty { LoraMix.family(file) },
                name = o.optString("name").ifEmpty { file },
                role = o.optString("role").ifEmpty { LoraMix.role(kind) },
                roleAbout = o.optString("role_about"),
                kind = kind,
                group = o.optString("group").ifEmpty { "Other" },
                blurb = o.optString("blurb"),
                trigger = o.optString("trigger"),
                defaultScale = o.optDouble("default_scale", 1.0),
                soundFile = if (o.isNull("sound_file")) null else o.optString("sound_file").ifEmpty { null },
                training = o.optBoolean("training", false),
                advanced = o.optBoolean("advanced", false),
            ))
        }
        val groups = ArrayList<LoraGroupInfo>()
        val ga = j.optJSONArray("groups") ?: JSONArray()
        for (i in 0 until ga.length()) {
            val o = ga.optJSONObject(i) ?: continue
            val members = o.optJSONArray("members")
            val files = (0 until (members?.length() ?: 0)).mapNotNull { n -> members?.optJSONObject(n)?.optString("file")?.ifEmpty { null } }
            groups.add(LoraGroupInfo(o.optString("name"), o.optString("about"), o.optBoolean("random", true), files))
        }
        return LoraCatalog(entries, groups, j.optString("prefix").ifEmpty { LORA_GROUP }, mixesFrom(j))
    }

    /** The catalog an older server would have sent: the .sound copy of a two-half LoRA folded into it,
     *  training leftovers and tools flagged, sorted the server's way. No saved mixes there. */
    private fun loraCatalogFromFiles(): LoraCatalog {
        val files = loras()
        val names = files.map { it.file }.toHashSet()
        val serverGroups = try {
            loraGroups()
        } catch (e: Exception) {
            emptyList()
        }
        val entries = files.filter { !(it.soundCopy && names.contains(LoraMix.family(it.file) + ".safetensors")) }.map { l ->
            val fam = LoraMix.family(l.file)
            val sound = fam + LoraMix.SOUND
            val group = l.group.ifEmpty { "Other" }
            LoraEntry(l.file, fam, LoraMix.displayName(l.name, fam), LoraMix.role(l.kind), LoraMix.roleAbout(l.kind), l.kind, group,
                l.blurb, l.trigger, l.scale, if (l.kind == "both" && sound != l.file && names.contains(sound)) sound else null,
                LoraMix.isTraining(l.file), group in LoraMix.ADVANCED_GROUPS)
        }
        val order = serverGroups.map { it.name }
        val sorted = entries.sortedWith(compareBy<LoraEntry>({ it.training }, { it.advanced },
            { order.indexOf(it.group).let { n -> if (n < 0) order.size else n } }, { it.group }, { it.name.lowercase() }))
        // a group is what the server listed, else every group a LoRA is in; "Tools" is never drawn at random
        val members = sorted.filter { !it.training }.groupBy { it.group }
        val groups = if (serverGroups.isNotEmpty())
            serverGroups.map { LoraGroupInfo(it.name, "", it.random, members[it.name]?.map { e -> e.file } ?: emptyList()) }
        else members.keys.map { LoraGroupInfo(it, "", it != "Tools", members[it]?.map { e -> e.file } ?: emptyList()) }
        return LoraCatalog(sorted, groups, LORA_GROUP, emptyList(), oldServer = true)
    }

    private fun mixesFrom(j: JSONObject): List<LoraMixSaved> {
        val arr = j.optJSONArray("mixes") ?: return emptyList()
        val out = ArrayList<LoraMixSaved>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val name = o.optString("name")
            if (name.isEmpty()) continue
            val lo = o.optJSONObject("loras") ?: JSONObject()
            val plan = LinkedHashMap<String, Double>()
            for (k in lo.keys()) plan[k] = lo.optDouble(k, 0.0)
            out.add(LoraMixSaved(name, plan))
        }
        return out
    }

    /** Save the rows as a named mix (admin; the same name again replaces it). Returns every saved mix. */
    fun saveLoraMix(name: String, loras: Map<String, Double>): List<LoraMixSaved> {
        val lo = JSONObject()
        for ((k, v) in loras) lo.put(k, v)
        val body = JSONObject().put("name", name).put("loras", lo)
        return mixesFrom(JSONObject(call("/api/loras/mixes", true, body.toString())))
    }

    fun deleteLoraMix(name: String): List<LoraMixSaved> =
        // a path segment: URLEncoder writes spaces as '+', which the server would read as a real '+'
        mixesFrom(JSONObject(callDelete("/api/loras/mixes/" + URLEncoder.encode(name, "UTF-8").replace("+", "%20"))))

    fun themeNames(): List<String> {
        val arr = JSONObject(call("/api/themes")).optJSONArray("themes") ?: return emptyList()
        val out = ArrayList<String>(arr.length())
        for (i in 0 until arr.length()) {
            val name = arr.optJSONObject(i)?.optString("name") ?: continue
            if (name.isNotEmpty()) out.add(name)
        }
        return out.sorted()
    }

    /** What the computer is handing out at /app/TenForward.apk: {version, build, size_mb, url}. */
    fun appVersion(): JSONObject? {
        val root = base ?: resolve(true) ?: return null
        return try {
            prober.newCall(Request.Builder().url("$root/api/app/version").build()).execute().use { r ->
                if (!r.isSuccessful) return null
                val body = r.body?.string() ?: return null
                val j = JSONObject(body)
                if (j.optInt("build", 0) > 0) j else null
            }
        } catch (e: Exception) {
            null
        }
    }

    /** ExoPlayer cannot send headers from a notification, so media carries the token in the address. */
    fun mediaUrl(song: Song): String {
        val root = base ?: ""
        return root + song.path + if (Prefs.token.isNotEmpty()) "?token=" + URLEncoder.encode(Prefs.token, "UTF-8") else ""
    }
}
