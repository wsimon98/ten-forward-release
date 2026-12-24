package org.tenforward.radio

import org.json.JSONArray
import org.json.JSONObject

data class Station(
    val id: String,
    val name: String,
    val color: String,
    val description: String,
    val ready: Int,
    val unplayed: Int,
    val queued: Int,
    val nextUp: String?,
    val instrumental: Boolean,
    /** The whole row as the server sent it, so the editor can show everything without a second call. */
    val raw: JSONObject,
) {
    /** Both names, and which field of the server's holds which. `name` above is always the main one. */
    val names: Names.Two by lazy { Names.of(raw) }
    /** The colour name, small beside the main one. Empty when the channel has only one name. */
    val second: String get() = names.second
    val favorites: Boolean get() = id == "favorites" || str("kind") == "favorites"

    /** A live channel (app 1.10.0): one station for everyone, the same song at the same moment. */
    val live: Boolean get() = on("live")

    fun str(key: String, dflt: String = ""): String {
        val v = raw.opt(key)
        if (v == null || v === JSONObject.NULL) return dflt
        return v.toString()
    }

    fun int(key: String, dflt: Int): Int = raw.optInt(key, dflt)

    fun on(key: String, dflt: Boolean = false): Boolean = when (val v = raw.opt(key)) {
        null, JSONObject.NULL -> dflt
        is Boolean -> v
        is Number -> v.toInt() != 0
        else -> v.toString() == "1" || v.toString().equals("true", true)
    }

    /** A list field (themes, style lines) as text: commas for the short ones, a line each for the long. */
    fun list(key: String, separator: String): String {
        val v = raw.opt(key)
        if (v == null || v === JSONObject.NULL) return ""
        if (v is JSONArray) {
            val out = ArrayList<String>(v.length())
            for (i in 0 until v.length()) out.add(v.optString(i))
            return out.filter { it.isNotEmpty() }.joinToString(separator)
        }
        return v.toString()
    }

    companion object {
        fun from(j: JSONObject): Station {
            val nu = j.optJSONObject("next_up")
            return Station(
                id = j.optString("id"),
                name = Names.of(j).main,
                color = j.optString("color", "teal"),
                description = j.optString("description", ""),
                ready = j.optInt("ready"),
                unplayed = j.optInt("unplayed"),
                queued = j.optInt("queued"),
                nextUp = nu?.optString("title"),
                instrumental = j.optInt("instrumental") == 1,
                raw = j,
            )
        }
    }
}

/** The channels to list on this phone: all but the ones hidden here. */
fun List<Station>.shown(): List<Station> = Prefs.hidden.let { h -> if (h.isEmpty()) this else filter { it.id !in h } }

/** All of them, the hidden ones last: for finding one by name, where the ones in sight win. */
fun List<Station>.shownFirst(): List<Station> = Prefs.hidden.let { h -> sortedBy { it.id in h } }

data class Song(
    val id: String,
    val title: String,
    val style: String,
    val stationId: String,
    val liked: Boolean,
    val durationS: Double,
    val path: String,
    val coverTrack: String = "",
    val coverArtist: String = "",
    val coverKind: String = "",
    val lastPlayed: Double = 0.0,
    val source: String = "",
    val tags: List<String> = emptyList(),
) {
    enum class Kind(val label: String) { ORIGINAL("Original"), COVER("Full cover"), VERSES("Real chorus, new verses") }

    /** Which of the three it is. The server says so itself, in cover_of.kind. */
    val kind: Kind get() = when {
        coverKind == "interpolation" || coverKind == "rewrite" -> Kind.VERSES
        coverKind.isNotEmpty() || coverTrack.isNotEmpty() || coverArtist.isNotEmpty() -> Kind.COVER
        else -> Kind.ORIGINAL
    }

    fun length(): String {
        val t = durationS.toInt().coerceAtLeast(0)
        return "%d:%02d".format(t / 60, t % 60)
    }

    /** The parts of a song the app needs to show and play it again later, in the server's own shape. */
    fun json(): JSONObject {
        val j = JSONObject().put("id", id).put("title", title).put("style", style).put("station_id", stationId)
            .put("liked", if (liked) 1 else 0).put("duration_s", durationS).put("source", source)
            .put("urls", JSONObject().put("mp3", path))
        if (kind != Kind.ORIGINAL) j.put("cover_of", JSONObject().put("track", coverTrack).put("artist", coverArtist).put("kind", coverKind))
        return j
    }

    /**
     * Somebody else's song, said out loud. A "cover" is their words sung in this channel's own
     * sound; an "interpolation" only borrows a piece of them. Null when the song is an original.
     * You should never have to guess which of the three you are listening to.
     */
    fun coverLine(): String? {
        if (coverTrack.isEmpty() && coverArtist.isEmpty()) return null
        val what = if (coverKind == "interpolation") "Interpolates" else "Cover of"
        val who = when {
            coverTrack.isNotEmpty() && coverArtist.isNotEmpty() -> "$coverTrack — $coverArtist"
            coverTrack.isNotEmpty() -> coverTrack
            else -> coverArtist
        }
        return "$what $who"
    }

    companion object {
        /** The server hands back relative media paths; the app puts its own base address in front. */
        fun from(j: JSONObject?): Song? {
            if (j == null) return null
            val urls = j.optJSONObject("urls") ?: return null
            val path = when {
                urls.has("mp3") -> urls.optString("mp3")
                urls.has("voiced") -> urls.optString("voiced")
                urls.has("master") -> urls.optString("master")
                else -> return null
            }
            if (path.isEmpty()) return null
            val cov = j.optJSONObject("cover_of")
            return Song(
                id = j.optString("id"),
                title = j.optString("title", "Untitled"),
                style = j.optString("style", ""),
                stationId = j.optString("station_id", ""),
                liked = j.optInt("liked") == 1,
                durationS = j.optDouble("duration_s", 0.0),
                path = path,
                coverTrack = cov?.optString("track") ?: "",
                coverArtist = cov?.optString("artist") ?: "",
                coverKind = cov?.optString("kind") ?: "",
                lastPlayed = if (j.isNull("last_played")) 0.0 else j.optDouble("last_played", 0.0),
                source = if (j.isNull("source")) "" else j.optString("source"),
                tags = j.optJSONArray("tags")?.let { a -> (0 until a.length()).map { a.optString(it) } } ?: emptyList(),
            )
        }
    }
}
