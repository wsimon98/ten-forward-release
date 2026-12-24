package org.tenforward.radio

import android.content.Context
import android.content.SharedPreferences

/** The handful of things the app remembers: the two addresses, who is signed in, the last channel. */
object Prefs {
    private lateinit var sp: SharedPreferences

    fun init(ctx: Context) {
        if (!::sp.isInitialized) sp = ctx.applicationContext.getSharedPreferences("tenforward", Context.MODE_PRIVATE)
    }

    private fun get(key: String, dflt: String = ""): String = sp.getString(key, dflt) ?: dflt
    private fun put(key: String, value: String) = sp.edit().putString(key, value).apply()

    var lanUrl: String
        get() = get("lan")
        set(v) = put("lan", v.trim())

    var tailUrl: String
        get() = get("tail")
        set(v) = put("tail", v.trim())

    var token: String
        get() = get("token")
        set(v) = put("token", v)

    var userName: String
        get() = get("user")
        set(v) = put("user", v)

    var lastStation: String
        get() = get("station")
        set(v) = put("station", v)

    /** The channel list as last seen, drawn before the computer answers (Keep). */
    var stationsJson: String
        get() = get("stations_json")
        set(v) = put("stations_json", v)

    /** A couple of hearted songs per channel, kept for when the computer is out of reach (Keep). */
    var favJson: String
        get() = get("fav_json")
        set(v) = put("fav_json", v)

    var shelfTurn: Int
        get() = sp.getInt("shelf_turn", 0)
        set(v) = sp.edit().putInt("shelf_turn", v).apply()

    /** Send problems to Ten Forward as well as keeping a copy here. */
    var reportProblems: Boolean
        get() = sp.getBoolean("report", true)
        set(v) = sp.edit().putBoolean("report", v).apply()

    /** Channels already announced as ready, so one channel is one notification however often it is seen. */
    val saidReady: Set<String>
        get() = sp.getStringSet("said_ready", emptySet()) ?: emptySet()

    fun rememberSaid(key: String) {
        val keep = LinkedHashSet(saidReady)
        keep.add(key)
        while (keep.size > 30) keep.remove(keep.first())
        sp.edit().putStringSet("said_ready", keep).apply()
    }

    /** Songs saved to the phone's Music folder from here: [{song, uri}] (Downloads). */
    var downloadsJson: String
        get() = get("downloads_json")
        set(v) = put("downloads_json", v)

    /** Songs known to have been asked for by hand (Library, Songs I made). */
    var askedFor: Set<String>
        get() = sp.getStringSet("asked_for", emptySet()) ?: emptySet()
        set(v) = sp.edit().putStringSet("asked_for", HashSet(v)).apply()

    /** Tells this phone from another listener on a live channel. The computer only counts them. */
    /**
     * This phone's own switch (the LIVE mark by the title, app 1.11.0). On: a live channel plays in step with
     * everybody. Off: this phone plays live channels as an ordinary radio (its own next song, pause carries on,
     * winding and going back work). It changes nothing for the channel or for anybody else.
     */
    var followLive: Boolean
        get() = get("follow_live", "1") != "0"
        set(v) = put("follow_live", if (v) "1" else "0")

    val phoneId: String
        get() {
            var v = get("phone_id")
            if (v.isEmpty()) {
                v = "phone-" + java.util.UUID.randomUUID().toString().take(12)
                put("phone_id", v)
            }
            return v
        }

    /** Channels hidden on this phone. Only this phone knows: the server's own switch takes a channel off everywhere
     *  and stops it making songs, which is not what hiding means here. */
    var hidden: Set<String>
        get() = sp.getStringSet("hidden_channels", emptySet())?.toSet() ?: emptySet()
        set(v) = sp.edit().putStringSet("hidden_channels", HashSet(v)).apply()

    /** A build the person said no to; the app stops asking about that one. */
    var skipBuild: Int
        get() = sp.getInt("skip_build", 0)
        set(v) = sp.edit().putInt("skip_build", v).apply()
}
