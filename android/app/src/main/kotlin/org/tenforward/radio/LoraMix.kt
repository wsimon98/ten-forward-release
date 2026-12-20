package org.tenforward.radio

/*
 * A channel's LoRA mix, kept free of Android and org.json so the load/save rules can be checked on their own.
 *
 * What a channel stores is {key: strength}: key = a LoRA file or "group:<name>" (any LoRA of that group, a different
 * one each song). A two-half LoRA X ("both") runs both halves at X's strength; when X.sound.safetensors is stored
 * too it sets the sound half's own strength, and the .sound copy alone is the sound half only.
 */

/** One LoRA as the pickers show it (GET /api/loras/catalog): a two-half LoRA is one entry, its .sound copy in soundFile. */
data class LoraEntry(
    val file: String,
    val family: String,
    val name: String,
    val role: String,
    val roleAbout: String,
    val kind: String,
    val group: String,
    val blurb: String,
    val trigger: String,
    val defaultScale: Double,
    val soundFile: String?,
    val training: Boolean,
    val advanced: Boolean,
)

/** A LoRA group: `random` = a channel can take "any of them"; members are LoRA files. */
data class LoraGroupInfo(val name: String, val about: String, val random: Boolean, val members: List<String>)

data class LoraMixSaved(val name: String, val loras: Map<String, Double>)

/** oldServer: built from /api/loras because the server has no catalog yet (no saved mixes there either). */
data class LoraCatalog(
    val loras: List<LoraEntry>,
    val groups: List<LoraGroupInfo>,
    val prefix: String,
    val mixes: List<LoraMixSaved>,
    val oldServer: Boolean = false,
) {
    fun byFile(file: String): LoraEntry? = loras.firstOrNull { it.file == file }
    fun bySound(file: String): LoraEntry? = loras.firstOrNull { it.soundFile == file }
    fun group(name: String): LoraGroupInfo? = groups.firstOrNull { it.name == name }
}

/**
 * One row of the editor. key is what the channel stores; soundKey is set for a two-half LoRA whose .sound copy
 * exists (then arr and snd are the two halves); otherwise only arr is used. A missing row (a file or group the
 * computer no longer has) is written back exactly as it came in.
 */
class LoraRow(
    val key: String,
    val soundKey: String?,
    var arr: Double,
    var snd: Double,
    val entry: LoraEntry?,
    val group: LoraGroupInfo?,
    val missing: Boolean,
) {
    val twoHalves: Boolean get() = soundKey != null
}

object LoraMix {
    const val SOUND = ".sound.safetensors"
    const val MAX = 2.0
    private val ROLES = mapOf("ar" to "Arrangement", "nar" to "Sound", "both" to "Arrangement + sound")
    private val ROLE_ABOUT = mapOf(
        "ar" to "steers what gets played: genre feel, instruments, the shape of the song",
        "nar" to "changes how it sounds: voice, tone and production",
        "both" to "steers what gets played and how it sounds",
    )
    val ADVANCED_GROUPS = setOf("Tools", "Sound quality")
    private val TRAINING = Regex("^(try-[0-9a-f]+-\\d+|.+-mid)$")

    fun role(kind: String): String = ROLES[kind] ?: "LoRA"
    fun roleAbout(kind: String): String = ROLE_ABOUT[kind] ?: ""

    /** 'grvl_ember.sound.safetensors' and 'grvl_ember.safetensors' are one LoRA: 'grvl_ember' (same rule as the server). */
    fun family(file: String): String {
        for (suffix in listOf(SOUND, ".safetensors")) if (file.endsWith(suffix)) return file.dropLast(suffix.length)
        return file
    }

    /** A Train-tab leftover: a 'Try it' copy (try-<run>-<step>) or the mid-run checkpoint (<name>-mid). */
    fun isTraining(file: String): Boolean = TRAINING.matches(family(file))

    /** 'tavern-songs (planner + sound)' -> 'Tavern songs'; names written by hand are kept (the server's display_name). */
    fun displayName(name: String, fam: String): String {
        var n = name.trim().replace(Regex("\\s*\\((planner \\+ sound|sound half, full speed|sound half)\\)\\s*$"), "")
        if (n.isEmpty()) n = fam
        if (n == fam && Regex("[a-z0-9_-]+").matches(n)) n = n.replace(Regex("[_-]+"), " ").trim().replaceFirstChar { it.uppercase() }
        return n
    }

    private fun same(a: Double, b: Double): Boolean = Math.round(a * 1000) == Math.round(b * 1000)
    private fun r3(v: Double): Double = Math.round(v.coerceIn(0.0, MAX) * 1000) / 1000.0

    /**
     * A channel's {key: strength} as rows, in the channel's own order:
     * {X: s} -> arr s, snd s;  {X: s, X.sound: s2} -> arr s, snd s2;  {X.sound: s2} alone -> arr 0, snd s2.
     * Anything the catalog does not know becomes a missing row, never dropped.
     */
    fun load(plan: Map<String, Double>, cat: LoraCatalog): MutableList<LoraRow> {
        val rows = ArrayList<LoraRow>()
        val used = HashSet<String>()
        for ((key, v) in plan) {
            if (key in used) continue
            used.add(key)
            if (key.startsWith(cat.prefix)) {
                val g = cat.group(key.removePrefix(cat.prefix))
                rows.add(LoraRow(key, null, v, v, null, g, g == null))
                continue
            }
            val e = cat.byFile(key)
            if (e != null) {
                val sk = e.soundFile
                if (e.kind == "both" && sk != null) {
                    val s2 = plan[sk]
                    if (s2 != null) used.add(sk)
                    rows.add(LoraRow(key, sk, v, s2 ?: v, e, null, false))
                } else {
                    rows.add(LoraRow(key, null, v, v, e, null, false))
                }
                continue
            }
            val parent = cat.bySound(key)
            if (parent != null) {
                // the sound half on its own; when the whole LoRA is stored too, its row (later in the list) takes this
                if (plan.containsKey(parent.file)) continue
                rows.add(LoraRow(parent.file, key, 0.0, v, parent, null, false))
                continue
            }
            rows.add(LoraRow(key, null, v, v, null, null, true))
        }
        return rows
    }

    /**
     * Rows back to {key: strength}: arr>0 and snd==arr -> {X: arr}; arr>0 and snd!=arr -> {X: arr, X.sound: snd};
     * arr==0 and snd>0 -> {X.sound: snd}; both 0 -> left out. Missing rows go back exactly as they came.
     */
    fun save(rows: List<LoraRow>): LinkedHashMap<String, Double> {
        val out = LinkedHashMap<String, Double>()
        for (r in rows) {
            if (r.missing) { out[r.key] = r.arr; continue }
            val a = r3(r.arr)
            val sk = r.soundKey
            if (sk == null) {
                if (a > 0) out[r.key] = a
                continue
            }
            val s = r3(r.snd)
            when {
                a > 0 && same(s, a) -> out[r.key] = a
                a > 0 -> { out[r.key] = a; out[sk] = s }
                s > 0 -> out[sk] = s
            }
        }
        return out
    }

    /** A new row for a LoRA picked from the catalog, at its own default strength (both halves alike). */
    fun rowFor(e: LoraEntry): LoraRow {
        val sk = if (e.kind == "both") e.soundFile else null
        return LoraRow(e.file, sk, e.defaultScale, e.defaultScale, e, null, false)
    }

    /** "Any of the group": its strength multiplies each LoRA's own default, so 1 = each at its own. */
    fun rowFor(g: LoraGroupInfo, prefix: String): LoraRow = LoraRow(prefix + g.name, null, 1.0, 1.0, null, g, false)

    /** The row already holding this LoRA or group, so picking it twice does not make two. */
    fun find(rows: List<LoraRow>, key: String): LoraRow? = rows.firstOrNull { it.key == key || it.soundKey == key }
}
