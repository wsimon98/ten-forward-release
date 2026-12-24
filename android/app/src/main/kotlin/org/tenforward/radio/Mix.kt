package org.tenforward.radio

import org.json.JSONObject

/** How a channel's new songs are shared out, in whole percent: full covers, real chorus with new verses, originals. */
data class Mix(val covers: Int, val verses: Int) {
    val originals: Int get() = 100 - covers - verses

    init {
        require(covers >= 0 && verses >= 0 && covers + verses <= 100) { "a mix totals 100" }
    }

    /** One kind up or down by `by`. What it gains or loses comes from originals first, then from the other. */
    fun nudge(kind: Int, by: Int): Mix {
        val v = intArrayOf(covers, verses, originals)
        val want = (v[kind] + by).coerceIn(0, 100)
        var left = want - v[kind]
        v[kind] = want
        for (k in listOf(2, 1, 0)) {
            if (k == kind) continue
            val take = if (left > 0) minOf(left, v[k]) else left
            v[k] -= take
            left -= take
            if (left == 0) break
        }
        return Mix(v[0], v[1])
    }

    /** The bar's two edges, dragged: where covers end and where new verses end, in percent. */
    fun edge(which: Int, at: Int): Mix {
        val a = covers
        val b = covers + verses
        return if (which == 0) { val x = at.coerceIn(0, b); Mix(x, b - x) }
        else { val x = at.coerceIn(a, 100); Mix(a, x - a) }
    }

    /** Both ways a server may keep it: the three-way `mix` (1.14, checked there) and the two shares under it. */
    fun put(j: JSONObject): JSONObject = j
        .put("cover_chance", covers / 100.0).put("interp_chance", verses / 100.0)
        .put("mix", JSONObject().put("cover", covers).put("interp", verses).put("original", originals))

    fun line(): String = "Covers $covers%, new verses $verses%, original $originals%"

    companion object {
        /** Why this channel cannot have covers (it has nothing to cover), or "" when it can or the server does not say. */
        fun noCovers(st: Station): String = st.raw.optJSONObject("mix")?.takeIf { !it.optBoolean("covers_ok", true) }?.optString("why") ?: ""

        /** From a channel as the server sends it. `dflt` is what a blank covers share follows; a blank
         *  new-verses share means about a third of the covers keep only the chorus. */
        fun of(st: Station?, dflt: Double = 0.0): Mix {
            val raw = st?.raw ?: return Mix(0, 0)
            raw.optJSONObject("mix")?.let { m ->        // the server's own reading of it
                val c = m.optInt("cover").coerceIn(0, 100)
                return Mix(c, m.optInt("interp").coerceIn(0, 100 - c))
            }
            fun num(k: String): Double? = if (raw.isNull(k)) null else raw.optDouble(k, Double.NaN).takeIf { !it.isNaN() }
            val share = (num("cover_chance") ?: dflt).coerceIn(0.0, 1.0)
            val interp = num("interp_chance")
            var c = Math.round(share * 100).toInt()
            var v = interp?.let { Math.round(it.coerceIn(0.0, 1.0) * 100).toInt() } ?: 0
            if (interp == null && c > 0) { v = Math.round(c / 3.0).toInt(); c -= v }
            if (c + v > 100) v = 100 - c
            return Mix(c, v)
        }
    }
}
