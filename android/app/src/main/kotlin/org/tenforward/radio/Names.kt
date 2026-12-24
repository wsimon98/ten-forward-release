package org.tenforward.radio

import org.json.JSONObject

/**
 * A channel has two names: the one that fits it (Heartbreak Motel) and its colour name (Blue Hour), which is what
 * people say out loud. The server keeps them in `name` and `real_name`, and which of the two is the main one has
 * changed over time, so the app works it out from what it is sent instead of trusting one order.
 */
object Names {
    val COLOURS = setOf(
        "red", "blue", "green", "yellow", "orange", "purple", "pink", "black", "white", "grey", "gray", "brown",
        "teal", "navy", "gold", "silver", "copper", "amber", "ivory", "indigo", "violet", "cyan", "magenta",
        "maroon", "crimson", "scarlet", "turquoise", "lime", "olive", "peach", "salmon", "bronze", "rose",
    )

    data class Two(val main: String, val second: String, val mainKey: String, val secondKey: String)

    /** "Blue Hour", "Green Radio", "Silver 2": a name that only says where on the dial it is. */
    fun colourish(name: String): Boolean {
        val w = words(name)
        if (w.isEmpty() || w.size > 3) return false
        if (w.last() == "hour") return true
        return w[0] in COLOURS && (w.size == 1 || w.last() == "radio" || w.last() == "channel" || w.last().toIntOrNull() != null)
    }

    private fun words(s: String): List<String> = s.lowercase().split(Regex("[^a-z0-9']+")).filter { it.isNotEmpty() }

    private fun text(j: JSONObject, key: String): String = if (j.isNull(key)) "" else j.optString(key).trim()

    fun of(j: JSONObject): Two {
        val name = text(j, "name")
        // a server that says it outright wins
        for (k in listOf("second_name", "color_name", "colour_name")) {
            val s = text(j, k)
            if (s.isNotEmpty() && name.isNotEmpty()) return Two(name, if (s == name) "" else s, "name", k)
        }
        val real = text(j, "real_name")
        // since server 1.14 `name` is always the main one; that server also sends the finished mix
        if (j.has("mix") && name.isNotEmpty()) return Two(name, if (real == name) "" else real, "name", "real_name")
        return when {
            real.isEmpty() || real == name -> Two(name.ifEmpty { text(j, "id") }, "", "name", "real_name")
            name.isEmpty() -> Two(real, "", "real_name", "name")
            colourish(name) && !colourish(real) -> Two(real, name, "real_name", "name")
            else -> Two(name, real, "name", "real_name")
        }
    }

    /** How this server stores the pair, judged from the channels it already has: (key of the main one, key of the other). */
    fun convention(list: List<Station>): Pair<String, String> =
        list.filter { it.second.isNotEmpty() }.groupingBy { it.names.mainKey to it.names.secondKey }.eachCount()
            .maxByOrNull { it.value }?.key ?: ("name" to "real_name")

    /** Write the two names the way the server keeps them. With only one name it always goes in `name`. */
    fun put(j: JSONObject, main: String, second: String, keys: Pair<String, String>) {
        if (second.isEmpty()) {
            j.put("name", main)
            j.put(if (keys.first == "name") keys.second else keys.first, "")
        } else {
            j.put(keys.first, main)
            j.put(keys.second, second)
        }
    }

    // Words said out loud, read the way the server's own find does (radio.py, find_station), so both land on one channel.
    private val CALL = Regex("\\b(?:please|play|put on|turn on|switch to|tune in(?: to)?|tune to|go to|the|my|a|some|channel|station|radio|hour|on|10fwd|ten forward)\\b")
    private val SAID = mapOf("one" to "1", "two" to "2", "three" to "3", "four" to "4", "gray" to "grey")

    private fun said(x: String): String = x.lowercase().replace("&", " and ").replace("'", "").replace("\u2019", "")
        .split(Regex("[^\\p{L}\\p{N}_]+")).filter { it.isNotEmpty() }.joinToString(" ") { SAID[it] ?: it }

    /** What is left once the words around the name are gone; all of it when nothing is. */
    private fun called(x: String): String = said(x).let { t -> CALL.replace(t, " ").split(' ').filter { it.isNotEmpty() }.joinToString(" ").ifEmpty { t } }

    private fun keys(st: Station) = listOf(st.name, st.second).filter { it.isNotEmpty() }

    /** "black channel", "blue hour", "play heartbreak motel": the channel somebody means, by either name. */
    fun match(words: String, list: List<Station>): Station? {
        val want = said(words)
        val bare = called(words)
        if (want.isEmpty()) return null
        list.firstOrNull { st -> keys(st).any { said(it) == want } }?.let { return it }
        list.firstOrNull { st -> keys(st).any { called(it) == bare } }?.let { return it }
        if (bare.length < 3) return null
        list.firstOrNull { st -> keys(st).any { " ${said(it)} ".contains(" $bare ") } }?.let { return it }
        // a name somewhere in a longer sentence: the longest one that is there
        return list.mapNotNull { st -> keys(st).map { called(it) }.filter { it.isNotEmpty() && " $want ".contains(" $it ") }.maxOfOrNull { it.length }?.let { st to it } }
            .maxByOrNull { it.second }?.first
    }

    /** Channels for a typed or spoken search, the one it most likely means first. A hidden one only when it is named. */
    fun search(words: String, list: List<Station>, hidden: Set<String> = emptySet()): List<Station> {
        val seen = list.filter { it.id !in hidden }
        val bare = called(words)
        if (bare.isEmpty()) return seen
        val part = seen.filter { st -> (keys(st) + st.color).any { said(it).contains(bare) } }
        return (listOfNotNull(match(words, list)) + part).distinctBy { it.id }
    }
}
