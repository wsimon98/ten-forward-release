package org.tenforward.radio

import android.app.AlertDialog
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.Executors

/**
 * A whole channel on one screen: hold a channel in the list to get here, or use + for a new one.
 * Only an admin may save — the server says no to anybody else, and this screen says so plainly.
 */
class StationEditActivity : BarActivity() {

    companion object {
        const val EXTRA_STATION = "station"
        /** A drafted channel, as POST /api/stations/quick answers: opened filled in, not saved. */
        const val EXTRA_DRAFT = "draft"
        private val COLORS = listOf("red", "orange", "amber", "gold", "yellow", "green", "teal", "blue", "navy", "indigo", "purple", "lav", "pink", "salmon", "peach", "copper", "brown", "ivory", "white", "silver", "grey", "black")
        /** Where a channel's covers come from: (value sent to the server, button text, example in the box). */
        private val COVER_FROM = listOf(
            Triple("", "ITS OWN ACTS", ""),
            Triple("artists", "ARTISTS", "staind, seether, rise against"),
            Triple("genre", "A GENRE", "country, southern rock, gangster rap"),
            Triple("years", "YEARS", "1930-1940  or  1999  or  the 90s"),
        )
        /** "Only these lyrics": how each new song is put together from the pasted words (value, button, what it does). */
        private val LOCK_SHAPES = listOf(
            Triple("sections", "MOVE PARTS AROUND", "Takes one of your songs and moves its parts around: verse order, how many choruses, where the bridge goes"),
            Triple("chant", "NEW CHANT", "Mixes all your lines into a new chant; (lines in brackets) become the crowd's answer"),
        )
        /** LoRA sliders run 0 to 1.50 in steps of 0.05: fine enough, and easy to hit with a thumb in the car. */
        private const val STEP = 0.05
        private const val STEPS = 30
    }

    private var station: Station? = null
    /** What quick create wrote, whole: the form has boxes for most of it, and the rest (its sound set, its
     *  colour, whether swearing is allowed) rides along to the save so nothing quietly falls off. */
    private var draft: JSONObject? = null
    private var draftName: String = ""
    private var lastSaid: String = ""          // what was typed last time, so Try again does not mean type again
    private var working: AlertDialog? = null
    private var favorites = false   // a channel of hearted songs: nothing about it is set here
    private var color: String = "teal"
    private var themeCatalog: List<String> = emptyList()

    private lateinit var head: TextView
    private lateinit var fName: EditText
    private lateinit var fDesc: EditText
    private lateinit var fThemes: EditText
    private lateinit var fStyles: EditText
    private lateinit var fMood: EditText
    private lateinit var fLength: EditText
    private lateinit var fAhead: EditText
    private lateinit var fMale: EditText
    private lateinit var fSecond: EditText
    private lateinit var mix: MixView
    private lateinit var fTopics: EditText
    private lateinit var fWords: EditText
    private lateinit var fOwnThemes: EditText
    private lateinit var btnWriter: TextView
    private var writers: List<Pair<String, String>> = emptyList()
    private var writerId = ""
    private lateinit var loraRowsView: LinearLayout
    private lateinit var loraNote: TextView
    /** The LoRAs the screen started from. Until the LoRA list arrives there are no rows, and a save sends these
     *  back untouched: a channel must never lose a LoRA because the list was slow or did not come. */
    private var lorasIn: Map<String, Double> = emptyMap()
    private var loraRows: MutableList<LoraRow>? = null
    private var catalog: LoraCatalog? = null
    private var catalogFailed = false
    private var showTraining = false
    private lateinit var swAuto: Switch
    private lateinit var swInst: Switch
    private lateinit var swOn: Switch
    private lateinit var swLive: Switch
    private lateinit var btnColor: TextView
    private lateinit var btnCoverFrom: TextView
    private lateinit var fCoverPick: EditText
    private lateinit var coverReading: TextView
    private var coverFrom: String = ""
    private var coverPolls = 0
    private lateinit var swLock: Switch
    private lateinit var btnLockShape: TextView
    private lateinit var fLockText: EditText
    private var lockShape: String = "sections"
    private lateinit var out: TextView

    private val io = Executors.newSingleThreadExecutor()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Prefs.init(this)
        ErrorLog.init(this)
        Keep.init(this)
        setContentView(R.layout.activity_station_edit)
        Screen.full(this)

        head = findViewById(R.id.head)
        fName = findViewById(R.id.f_name)
        fDesc = findViewById(R.id.f_desc)
        fThemes = findViewById(R.id.f_themes)
        fStyles = findViewById(R.id.f_styles)
        fMood = findViewById(R.id.f_mood)
        fLength = findViewById(R.id.f_length)
        fAhead = findViewById(R.id.f_ahead)
        fMale = findViewById(R.id.f_male)
        fSecond = findViewById(R.id.f_second)
        mix = findViewById(R.id.mix)
        fTopics = findViewById(R.id.f_topics)
        fWords = findViewById(R.id.f_words)
        fOwnThemes = findViewById(R.id.f_kthemes)
        btnWriter = findViewById(R.id.btn_writer)
        loraRowsView = findViewById(R.id.lora_rows)
        loraNote = findViewById(R.id.lora_note)
        swAuto = findViewById(R.id.sw_auto)
        swInst = findViewById(R.id.sw_inst)
        swOn = findViewById(R.id.sw_on)
        swLive = findViewById(R.id.sw_live)
        btnColor = findViewById(R.id.btn_color)
        btnCoverFrom = findViewById(R.id.btn_cover_from)
        fCoverPick = findViewById(R.id.f_cover_pick)
        coverReading = findViewById(R.id.cover_reading)
        swLock = findViewById(R.id.sw_lock)
        btnLockShape = findViewById(R.id.btn_lock_shape)
        fLockText = findViewById(R.id.f_lock_text)
        out = findViewById(R.id.out)

        val raw = intent.getStringExtra(EXTRA_STATION)
        station = if (raw.isNullOrEmpty()) null else try {
            Station.from(JSONObject(raw))
        } catch (e: Exception) {
            null
        }
        favorites = station?.let { it.str("kind") == "favorites" || it.id == "favorites" } ?: false
        fill()
        intent.getStringExtra(EXTRA_DRAFT)?.let { d -> try { useDraft(JSONObject(d)) } catch (e: Exception) { ErrorLog.note("channel", "could not open the draft", e) } }

        btnWriter.setOnClickListener { pickWriter() }
        btnColor.setOnClickListener { pickColor() }
        btnCoverFrom.setOnClickListener { pickCoverFrom() }
        btnLockShape.setOnClickListener { pickLockShape() }
        swLock.setOnCheckedChangeListener { _, on ->
            showLock()
            if (on && fLockText.text.toString().isBlank()) fLockText.requestFocus()
        }
        findViewById<View>(R.id.btn_lora_add).setOnClickListener { addLora() }
        findViewById<View>(R.id.btn_mixes).setOnClickListener { mixes() }
        loraNote.setOnClickListener { if (catalogFailed) loadCatalog() }
        findViewById<View>(R.id.btn_quick).setOnClickListener { quickCreate() }
        findViewById<View>(R.id.btn_themes).setOnClickListener { pickThemes() }
        findViewById<View>(R.id.btn_save).setOnClickListener { save() }
        findViewById<View>(R.id.btn_make).setOnClickListener { makeOne() }
        findViewById<View>(R.id.btn_delete).setOnClickListener { askDelete() }
        findViewById<View>(R.id.btn_close).setOnClickListener { finish() }

        io.execute {
            val names = try {
                Api.themeNames()
            } catch (e: Exception) {
                emptyList()
            }
            main.post { themeCatalog = names }
            val who = try {
                ensureBase()
                Api.writerModels()
            } catch (e: Exception) {
                emptyList()
            }
            val share = try {
                if (station?.raw?.isNull("cover_chance") == true) Api.defaultCoverShare() else 0.0
            } catch (e: Exception) {
                0.0
            }
            main.post {
                writers = who
                if (share > 0 && !mix.touched) mix.set(Mix.of(station, share))
                showWriter()
            }
        }
        loadCatalog()
    }

    // ---------------------------------------------------------------- what is on the screen
    private fun fill() {
        val st = station
        head.text = if (st == null) "NEW CHANNEL" else st.name.uppercase()
        fName.setText(st?.name ?: "")
        fSecond.setText(st?.second ?: "")
        fDesc.setText(st?.description ?: "")
        fThemes.setText(st?.list("themes", ", ") ?: "")
        fStyles.setText(st?.list("style_prompts", "\n") ?: "")
        fMood.setText(st?.str("mood") ?: "")
        fLength.setText((st?.int("duration_s", 300) ?: 300).toString())
        fAhead.setText((st?.int("keep_ahead", 4) ?: 4).toString())
        val male = st?.raw?.opt("male_ratio")
        fMale.setText(if (male == null || male === JSONObject.NULL) "" else Math.round((male.toString().toDoubleOrNull() ?: 0.0) * 100).toString())
        mix.set(Mix.of(st))
        fTopics.setText(st?.list("custom_topics", "\n") ?: "")
        fWords.setText(st?.list("custom_words", "\n") ?: "")
        fOwnThemes.setText(st?.list("custom_themes", "\n") ?: "")
        writerId = st?.str("writer_model") ?: ""
        showWriter()
        // every LoRA on the channel (this screen used to keep only the first, and saving dropped the rest)
        startLoras(planOf(st?.raw?.optJSONObject("loras")))
        swAuto.isChecked = st?.on("auto_generate", true) ?: true
        swInst.isChecked = st?.on("instrumental", false) ?: false
        swOn.isChecked = st?.on("enabled", true) ?: true
        swLive.isChecked = st?.on("live", false) ?: true     // a new channel starts Live
        color = st?.color?.ifEmpty { "teal" } ?: "teal"
        showColor()
        coverFrom = st?.str("cover_from") ?: ""
        fCoverPick.setText(st?.str("cover_pick") ?: "")
        showCoverFrom()
        if (st != null && coverFrom.isNotEmpty()) loadCoverReading(st.id)
        swLock.isChecked = st?.on("lyrics_lock", false) ?: false
        fLockText.setText(st?.str("lock_text") ?: "")
        lockShape = st?.str("lock_shape")?.takeIf { s -> LOCK_SHAPES.any { it.first == s } } ?: "sections"
        findViewById<View>(R.id.btn_quick).visibility = if (st == null && !favorites) View.VISIBLE else View.GONE
        findViewById<View>(R.id.btn_delete).visibility = if (st == null || favorites) View.GONE else View.VISIBLE
        findViewById<View>(R.id.btn_make).visibility = if (st == null || favorites) View.GONE else View.VISIBLE
        // a Favorites channel writes nothing, so everything about writing goes away (Live stays: it can be a live channel)
        for (id in intArrayOf(R.id.row_themes, R.id.f_themes, R.id.lbl_styles, R.id.f_styles, R.id.lbl_mood,
                              R.id.f_mood, R.id.row_numbers, R.id.row_lora, R.id.row_mix, R.id.row_cover_from, R.id.sw_auto, R.id.sw_inst,
                              R.id.sw_lock)) {
            findViewById<View>(id).visibility = if (favorites) View.GONE else View.VISIBLE
        }
        showLock()
        showWriter()
        if (favorites) {
            findViewById<View>(R.id.f_second).isEnabled = false
            fCoverPick.visibility = View.GONE
            coverReading.visibility = View.GONE
        }
        findViewById<TextView>(R.id.counts).text = when {
            favorites -> "${st?.ready ?: 0} songs with a heart on them. Heart one anywhere and it turns up here; take the heart off and it leaves. It keeps playing on its own channel either way."
            st != null -> "${st.unplayed} new · ${st.ready} in all" + if (st.queued > 0) " · ${st.queued} being made" else ""
            else -> "A new channel starts empty and fills itself once it is on."
        }
    }

    /** Keywords and the choice of writer: only where the computer knows about them. */
    private fun canWrite(): Boolean = !favorites && (writers.isNotEmpty() || station?.raw?.has("writer_model") == true)

    private fun showWriter() {
        findViewById<View>(R.id.row_keywords).visibility = if (canWrite()) View.VISIBLE else View.GONE
        btnWriter.text = writers.firstOrNull { it.first == writerId.ifEmpty { "local" } }?.second
            ?: if (writerId == "sonnet") "Claude Sonnet" else "Local uncensored"
    }

    private fun pickWriter() {
        if (writers.isEmpty()) {
            Toast.makeText(this, "The list of writers has not arrived yet", Toast.LENGTH_SHORT).show()
            return
        }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Who writes the words")
            .setItems(writers.map { it.second }.toTypedArray()) { _, i -> writerId = writers[i].first; showWriter() }
            .show()
    }

    private fun lines(f: EditText) = org.json.JSONArray(f.text.toString().split('\n').map { it.trim() }.filter { it.isNotEmpty() })

    private fun showColor() {
        btnColor.text = color.uppercase()
        btnColor.setTextColor(Lcars.color(this, color))
    }

    private fun pickColor() {
        val names = COLORS.map { it.uppercase() }.toTypedArray()
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Colour")
            .setItems(names) { _, which ->
                color = COLORS[which]
                showColor()
            }
            .show()
    }

    // ---------------------------------------------------------------- the channel's LoRAs
    // A channel holds several LoRAs, each at its own strength ({key: strength}; LoraMix has the rules). The list
    // comes from /api/loras/catalog: one entry per LoRA with plain names, instead of every file twice.

    private fun loadCatalog() {
        catalogFailed = false
        if (loraRows == null) showLoras()
        io.execute {
            val c = try {
                ensureBase()
                Api.loraCatalog()
            } catch (e: Exception) {
                null
            }
            main.post {
                if (c == null) {
                    catalogFailed = true
                } else {
                    catalog = c
                    if (loraRows == null) loraRows = LoraMix.load(lorasIn, c)
                }
                showLoras()
            }
        }
    }

    private fun planOf(o: JSONObject?): LinkedHashMap<String, Double> {
        val plan = LinkedHashMap<String, Double>()
        if (o != null) for (k in o.keys()) plan[k] = o.optDouble(k, 0.0)
        return plan
    }

    /** The screen starts over from these LoRAs (the channel's own, or quick create's). */
    private fun startLoras(plan: Map<String, Double>) {
        lorasIn = plan
        loraRows = catalog?.let { LoraMix.load(plan, it) }
        showLoras()
    }

    private fun dp(v: Int): Int = Math.round(v * resources.displayMetrics.density)

    private fun fmt(v: Double): String = String.format(Locale.US, "%.2f", v)

    private fun groupName(r: LoraRow): String = r.key.removePrefix(catalog?.prefix ?: Api.LORA_GROUP)

    private fun rowName(r: LoraRow): String = when {
        r.key.startsWith(catalog?.prefix ?: Api.LORA_GROUP) -> "Any ${groupName(r)} LoRA"
        r.entry != null -> r.entry.name
        else -> r.key
    }

    private fun rowRole(r: LoraRow): String {
        val e = r.entry
        val g = r.group
        return when {
            r.missing -> "(missing) not on the computer now: kept as it is"
            g != null -> "Any of group  ·  a different one each song" + if (!g.random) "  ·  never drawn at random" else ""
            e != null -> e.role + "  ·  " + e.group + if (e.training) "  ·  training checkpoint" else ""
            else -> ""
        }
    }

    /** Arrangement = salmon, sound = gold, both = orange, a group = lavender, missing = red. */
    private fun rowColor(r: LoraRow): String = when {
        r.missing -> "red"
        r.group != null -> "lav"
        else -> when (r.entry?.kind) {
            "ar" -> "salmon"
            "nar" -> "gold"
            "both" -> "orange"
            else -> "teal"
        }
    }

    private fun strengthText(r: LoraRow): String = when {
        r.missing -> fmt(r.arr) + "  (missing)"
        r.twoHalves -> "arrangement ${fmt(r.arr)}  ·  sound ${fmt(r.snd)}"
        else -> fmt(r.arr)
    }

    private fun showLoras() {
        loraRowsView.removeAllViews()
        val rows = loraRows
        loraNote.text = when {
            rows == null && catalogFailed && lorasIn.isNotEmpty() ->
                "Could not get the LoRA list: tap here to try again. Saving keeps this channel's LoRAs as they are."
            rows == null && catalogFailed -> "Could not get the LoRA list: tap here to try again."
            rows == null -> "Getting the LoRA list…"
            rows.isEmpty() -> "None: songs are made without a LoRA."
            catalog?.oldServer == true -> "The computer runs an older 10FWD: saved mixes come with the update."
            else -> ""
        }
        loraNote.visibility = if (loraNote.text.isEmpty()) View.GONE else View.VISIBLE
        if (rows != null) for (r in rows) loraRowsView.addView(rowView(r))
    }

    /** One row: a coloured bar, the name and what it is (tap it to read more), ✕, and one slider or two. */
    private fun rowView(r: LoraRow): View {
        val row = LinearLayout(this)
        row.orientation = LinearLayout.HORIZONTAL
        row.setBackgroundResource(R.drawable.bg_panel)
        row.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            .apply { topMargin = dp(8) }
        val bar = View(this)
        bar.setBackgroundColor(Lcars.color(this, rowColor(r)))
        row.addView(bar, LinearLayout.LayoutParams(dp(8), ViewGroup.LayoutParams.MATCH_PARENT))

        val box = LinearLayout(this)
        box.orientation = LinearLayout.VERTICAL
        box.setPadding(dp(10), dp(6), dp(6), dp(6))
        row.addView(box, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))

        val top = LinearLayout(this)
        top.orientation = LinearLayout.HORIZONTAL
        top.gravity = Gravity.CENTER_VERTICAL
        val words = LinearLayout(this)
        words.orientation = LinearLayout.VERTICAL
        words.minimumHeight = dp(48)
        words.gravity = Gravity.CENTER_VERTICAL
        words.setOnClickListener { about(r) }
        words.setOnLongClickListener { about(r); true }
        val name = TextView(this)
        name.text = rowName(r)
        name.setTextColor(getColor(R.color.peach))
        name.textSize = 15f
        name.setTypeface(null, Typeface.BOLD)
        name.maxLines = 2
        name.ellipsize = TextUtils.TruncateAt.END
        words.addView(name)
        val role = TextView(this)
        role.text = rowRole(r)
        role.setTextColor(getColor(if (r.missing) R.color.salmon else R.color.lav))
        role.textSize = 12f
        words.addView(role)
        top.addView(words, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        val x = TextView(this)
        x.text = "✕"
        x.gravity = Gravity.CENTER
        x.setTextColor(getColor(R.color.salmon))
        x.textSize = 18f
        x.setTypeface(null, Typeface.BOLD)
        x.setBackgroundResource(R.drawable.bg_button)
        x.contentDescription = "Take ${rowName(r)} off"
        x.setOnClickListener { loraRows?.remove(r); showLoras() }
        top.addView(x, LinearLayout.LayoutParams(dp(52), dp(48)).apply { marginStart = dp(8) })
        box.addView(top)

        when {
            r.missing -> {
                // nothing to slide: it is written back exactly as it came, unless ✕ takes it off
                val t = TextView(this)
                t.text = "Strength ${fmt(r.arr)}"
                t.setTextColor(getColor(R.color.muted))
                t.textSize = 13f
                t.setPadding(0, dp(4), 0, dp(4))
                box.addView(t)
            }
            r.twoHalves -> {
                box.addView(slider("Arrangement", r.arr, "salmon") { r.arr = it })
                box.addView(slider("Sound", r.snd, "gold") { r.snd = it })
            }
            else -> box.addView(slider("Strength", r.arr, rowColor(r)) { r.arr = it })
        }
        return row
    }

    /** A labelled SeekBar 0..1.50. The value only changes when a finger moves it, so a channel saved at 1.8 from
     *  the web page stays 1.8 unless it is touched here. */
    private fun slider(label: String, value: Double, color: String, set: (Double) -> Unit): View {
        val line = LinearLayout(this)
        line.orientation = LinearLayout.HORIZONTAL
        line.gravity = Gravity.CENTER_VERTICAL
        val l = TextView(this)
        l.text = label
        l.setTextColor(getColor(R.color.lav))
        l.textSize = 12f
        line.addView(l, LinearLayout.LayoutParams(dp(84), ViewGroup.LayoutParams.WRAP_CONTENT))
        val num = TextView(this)
        num.text = fmt(value)
        num.setTextColor(Lcars.color(this, color))
        num.textSize = 15f
        num.setTypeface(null, Typeface.BOLD)
        num.gravity = Gravity.END or Gravity.CENTER_VERTICAL
        val seek = SeekBar(this)
        seek.max = STEPS
        seek.progress = Math.round(value / STEP).toInt().coerceIn(0, STEPS)
        val tint = ColorStateList.valueOf(Lcars.color(this, color))
        seek.progressTintList = tint
        seek.thumbTintList = tint
        seek.contentDescription = label
        seek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar, p: Int, fromUser: Boolean) {
                if (!fromUser) return
                val v = Math.round(p * STEP * 100) / 100.0
                set(v)
                num.text = fmt(v)
            }
            override fun onStartTrackingTouch(sb: SeekBar) {}
            override fun onStopTrackingTouch(sb: SeekBar) {}
        })
        line.addView(seek, LinearLayout.LayoutParams(0, dp(48), 1f))
        line.addView(num, LinearLayout.LayoutParams(dp(52), ViewGroup.LayoutParams.WRAP_CONTENT))
        return line
    }

    /** What a row is: its role, what it does, its trigger word and file; a group's members; why one is missing. */
    private fun about(r: LoraRow) {
        val e = r.entry
        val g = r.group
        val sb = StringBuilder()
        when {
            r.missing -> sb.append("This channel names ").append(r.key)
                .append(", which the computer does not have now (deleted or renamed). Saving keeps it on the channel as it is; ✕ takes it off.")
            g != null -> {
                if (g.about.isNotEmpty()) sb.append(g.about).append("\n\n")
                sb.append("Every song draws one LoRA of this group, never the same one twice running. The strength multiplies each one's own: 1.00 = each at its own strength.")
                val names = g.members.map { f -> catalog?.byFile(f)?.name ?: f }
                if (names.isNotEmpty()) sb.append("\n\nIn it: ").append(names.joinToString(", "))
                if (!g.random) sb.append("\n\nThis group is never drawn at random, so on a channel it does nothing.")
            }
            e != null -> {
                sb.append(e.role)
                if (e.roleAbout.isNotEmpty()) sb.append(": ").append(e.roleAbout)
                if (e.blurb.isNotEmpty()) sb.append("\n\n").append(e.blurb)
                if (e.trigger.isNotEmpty()) sb.append("\n\nTrigger word: ").append(e.trigger).append(" (put in front of the style by itself)")
                if (r.twoHalves) sb.append("\n\nArrangement and Sound can be set apart. Arrangement at 0 keeps only the sound half.")
                sb.append("\n\nGroup: ").append(e.group).append("\nFile: ").append(e.file)
                e.soundFile?.let { sb.append("\nSound half: ").append(it) }
            }
        }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle(rowName(r))
            .setMessage(sb.toString())
            .setPositiveButton("OK", null)
            .show()
    }

    private fun catalogOrSay(): LoraCatalog? {
        val c = catalog
        if (c == null || loraRows == null) {
            Toast.makeText(this, if (catalogFailed) "Could not get the LoRA list. Trying again…" else "The LoRA list has not arrived yet",
                Toast.LENGTH_SHORT).show()
            if (catalogFailed) loadCatalog()
            return null
        }
        return c
    }

    /** + ADD LORA: first the group, then "any of them" or one LoRA. Training leftovers and tools stay folded away. */
    private fun addLora() {
        val cat = catalogOrSay() ?: return
        val shown = cat.loras.filter { showTraining || (!it.training && !it.advanced) }
        val hidden = cat.loras.size - shown.size
        val byGroup = shown.groupBy { it.group }     // the catalog comes sorted, so this keeps the server's group order
        val order = byGroup.keys.toList()
        val toggle = showTraining || hidden > 0
        val names = order.map { g -> "$g  (${byGroup[g]?.size ?: 0})" } +
            if (!toggle) emptyList<String>() else listOf(if (showTraining) "Hide training checkpoints & tools" else "Show training checkpoints & tools ($hidden)")
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Add a LoRA: pick a group")
            .setItems(names.toTypedArray()) { _, which ->
                if (which >= order.size) {
                    showTraining = !showTraining
                    addLora()
                } else {
                    pickInGroup(order[which], byGroup[order[which]] ?: emptyList())
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun pickInGroup(group: String, members: List<LoraEntry>) {
        val cat = catalog ?: return
        val g = cat.group(group)
        val any = g != null && g.random && g.members.isNotEmpty()
        val head = if (any) listOf("ANY $group LORA  ·  a different one each song") else emptyList()
        val names = head + members.map { it.name + "  ·  " + it.role + if (it.training) "  ·  training" else "" }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle(group)
            .setItems(names.toTypedArray()) { _, which ->
                if (g != null && any && which == 0) addRow(LoraMix.rowFor(g, cat.prefix))
                else addRow(LoraMix.rowFor(members[which - head.size]))
            }
            .setNegativeButton("Back") { _, _ -> addLora() }
            .show()
    }

    private fun addRow(row: LoraRow) {
        val rows = loraRows ?: return
        val have = LoraMix.find(rows, row.key) ?: row.soundKey?.let { LoraMix.find(rows, it) }
        if (have != null) {
            Toast.makeText(this, "${rowName(have)} is already on this channel", Toast.LENGTH_SHORT).show()
            return
        }
        rows.add(row)
        showLoras()
    }

    // ---------------------------------------------------------------- saved LoRA mixes
    private fun mixes() {
        val cat = catalogOrSay() ?: return
        if (cat.oldServer) {
            Toast.makeText(this, "Saved mixes need the newer 10FWD on the computer", Toast.LENGTH_LONG).show()
            return
        }
        val names = listOf("Save these as a mix…") + cat.mixes.map { m -> "${m.name}  (${LoraMix.load(m.loras, cat).size})" }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle(if (cat.mixes.isEmpty()) "LoRA mixes: none saved yet" else "LoRA mixes")
            .setItems(names.toTypedArray()) { _, which ->
                if (which == 0) askMixName() else showMix(cat.mixes[which - 1])
            }
            .setNegativeButton("Close", null)
            .show()
    }

    private fun showMix(m: LoraMixSaved) {
        val cat = catalog ?: return
        val text = LoraMix.load(m.loras, cat).joinToString("\n") { r -> rowName(r) + ":  " + strengthText(r) }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle(m.name)
            .setMessage(text.ifEmpty { "Nothing in it." })
            .setPositiveButton("Use it") { _, _ -> useMix(m) }
            .setNeutralButton("Delete") { _, _ -> askDeleteMix(m) }
            .setNegativeButton("Back") { _, _ -> mixes() }
            .show()
    }

    private fun useMix(m: LoraMixSaved) {
        val cat = catalog ?: return
        val now = loraRows ?: return
        val use = {
            loraRows = LoraMix.load(m.loras, cat)
            showLoras()
            Toast.makeText(this, "${m.name} is in: press SAVE to keep it", Toast.LENGTH_SHORT).show()
        }
        if (now.isEmpty()) {
            use()
            return
        }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Use ${m.name}?")
            .setMessage("It takes the place of the ${now.size} LoRA row(s) here. Nothing is saved until you press SAVE.")
            .setPositiveButton("Replace") { _, _ -> use() }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun askMixName() {
        val rows = loraRows ?: return
        // missing ones are left out: the server would not keep a LoRA it does not have
        val plan = LoraMix.save(rows.filter { !it.missing })
        if (plan.isEmpty()) {
            Toast.makeText(this, "Add a LoRA and turn it up above 0 first", Toast.LENGTH_SHORT).show()
            return
        }
        val input = EditText(this)
        input.setText(fName.text.toString().trim())
        input.hint = "Mix name"
        input.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_WORDS
        input.filters = arrayOf(InputFilter.LengthFilter(40))
        input.setSingleLine()
        input.setTextColor(getColor(R.color.peach))
        input.selectAll()
        val box = LinearLayout(this)
        box.setPadding(dp(20), dp(8), dp(20), 0)
        box.addView(input, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Save these as a mix")
            .setMessage("A mix with the same name is replaced.")
            .setView(box)
            .setPositiveButton("Save") { _, _ ->
                val name = input.text.toString().trim()
                if (name.isEmpty()) Toast.makeText(this, "Give the mix a name", Toast.LENGTH_SHORT).show()
                else saveMix(name, plan)
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun saveMix(name: String, plan: Map<String, Double>) {
        io.execute {
            try {
                ensureBase()
                val ms = Api.saveLoraMix(name, plan)
                main.post {
                    catalog = catalog?.copy(mixes = ms)
                    Toast.makeText(this, "Mix $name saved", Toast.LENGTH_SHORT).show()
                }
            } catch (e: Exception) {
                main.post { Toast.makeText(this, why(e), Toast.LENGTH_LONG).show() }
            }
        }
    }

    private fun askDeleteMix(m: LoraMixSaved) {
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Delete the mix ${m.name}?")
            .setMessage("Channels using these LoRAs keep them; only the saved mix goes.")
            .setPositiveButton("Delete") { _, _ ->
                io.execute {
                    try {
                        ensureBase()
                        val ms = Api.deleteLoraMix(m.name)
                        main.post {
                            catalog = catalog?.copy(mixes = ms)
                            Toast.makeText(this, "${m.name} deleted", Toast.LENGTH_SHORT).show()
                        }
                    } catch (e: Exception) {
                        main.post { Toast.makeText(this, why(e), Toast.LENGTH_LONG).show() }
                    }
                }
            }
            .setNegativeButton("Keep it", null)
            .show()
    }

    // ---------------------------------------------------------------- what the channel covers
    private fun showCoverFrom() {
        val kind = COVER_FROM.firstOrNull { it.first == coverFrom } ?: COVER_FROM[0]
        coverFrom = kind.first
        btnCoverFrom.text = kind.second
        fCoverPick.hint = kind.third
        fCoverPick.visibility = if (coverFrom.isEmpty() || favorites) View.GONE else View.VISIBLE
        if (coverFrom.isEmpty()) coverReading.visibility = View.GONE
    }

    // ---------------------------------------------------------------- "Only these lyrics"
    private fun showLock() {
        val on = swLock.isChecked && !favorites
        for (id in intArrayOf(R.id.row_lock_shape, R.id.f_lock_text, R.id.lock_note)) {
            findViewById<View>(id).visibility = if (on) View.VISIBLE else View.GONE
        }
        btnLockShape.text = (LOCK_SHAPES.firstOrNull { it.first == lockShape } ?: LOCK_SHAPES[0]).second
    }

    private fun pickLockShape() {
        val names = LOCK_SHAPES.map { it.second + " — " + it.third }.toTypedArray()
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Each new song")
            .setItems(names) { _, which ->
                lockShape = LOCK_SHAPES[which].first
                showLock()
            }
            .show()
    }

    private fun pickCoverFrom() {
        val names = COVER_FROM.map { it.second }.toTypedArray()
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Covers come from")
            .setItems(names) { _, which ->
                coverFrom = COVER_FROM[which].first
                showCoverFrom()
                if (coverFrom.isNotEmpty()) fCoverPick.requestFocus()
            }
            .show()
    }

    /** What the server took the covers choice to mean, polled while it is still reading it. */
    private fun loadCoverReading(stationId: String) {
        coverPolls = 0
        coverReading.visibility = View.VISIBLE
        coverReading.text = "Reading what you typed…"
        pollCoverReading(stationId)
    }

    private fun pollCoverReading(stationId: String) {
        io.execute {
            val r = try {
                ensureBase()
                Api.stationCovers(stationId)
            } catch (e: Exception) {
                null
            }
            main.post {
                if (isFinishing || coverFrom.isEmpty()) return@post
                if (r == null) {
                    coverReading.text = "Could not ask what the covers choice was read as."
                    return@post
                }
                coverReading.text = readingText(r)
                val status = r.optString("status")
                if ((status == "waiting" || status == "working" || r.optBoolean("working")) && coverPolls++ < 90) {
                    main.postDelayed({ pollCoverReading(stationId) }, 4000)
                }
            }
        }
    }

    private fun readingText(r: JSONObject): String {
        val status = r.optString("status")
        if (status == "off") return ""
        val items = r.optJSONArray("items")
        if (status == "waiting" || (status == "working" && items == null)) return "Reading what you typed…"
        val sb = StringBuilder(if (status == "ready") "Read as:" else r.optString("note", "Could not read that."))
        if (items != null) for (i in 0 until items.length()) {
            val item = items.optJSONObject(i) ?: continue
            sb.append("\n").append(item.optString("typed")).append(" → ")
            sb.append(if (item.isNull("read_as")) "not understood" else item.optString("read_as"))
            val acts = item.optJSONArray("acts")
            if (acts != null && acts.length() > 0) {
                val names = (0 until minOf(acts.length(), 5)).map { n -> acts.optString(n) }
                sb.append(" (").append(names.joinToString(", ")).append(if (acts.length() > 5) "…)" else ")")
            }
            if (item.has("songs")) sb.append(" · ").append(item.optInt("songs")).append(" songs")
        }
        if (status == "ready") sb.append("\n").append(r.optInt("unsung")).append(" songs waiting to be covered.")
        if (r.optBoolean("working")) sb.append("\nStill looking…")
        return sb.toString()
    }

    private fun pickThemes() {
        if (themeCatalog.isEmpty()) {
            Toast.makeText(this, "The theme list has not arrived yet", Toast.LENGTH_SHORT).show()
            return
        }
        val all = themeCatalog.toTypedArray()
        val chosen = fThemes.text.toString().split(",").map { it.trim().lowercase() }.filter { it.isNotEmpty() }.toMutableSet()
        val checked = BooleanArray(all.size) { chosen.contains(all[it].lowercase()) }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("What this channel sings about")
            .setMultiChoiceItems(all, checked) { _, which, isChecked ->
                if (isChecked) chosen.add(all[which].lowercase()) else chosen.remove(all[which].lowercase())
            }
            .setPositiveButton("Use these") { _, _ ->
                val keep = all.filter { chosen.contains(it.lowercase()) }
                fThemes.setText(keep.joinToString(", "))
            }
            .setNeutralButton("Anything") { _, _ -> fThemes.setText("") }
            .setNegativeButton("Cancel", null)
            .show()
    }

    // ---------------------------------------------------------------- quick create
    private fun quickCreate() {
        val view = layoutInflater.inflate(R.layout.dialog_quick, null)
        val text = view.findViewById<EditText>(R.id.q_text)
        if (lastSaid.isNotEmpty()) text.setText(lastSaid)
        val inst = view.findViewById<Switch>(R.id.q_inst)
        val explicit = view.findViewById<Switch>(R.id.q_explicit)
        val cover = view.findViewById<EditText>(R.id.q_cover)
        val mins = view.findViewById<EditText>(R.id.q_mins)
        val coverRow = view.findViewById<LinearLayout>(R.id.q_cover_row)
        inst.setOnCheckedChangeListener { _, on -> coverRow.visibility = if (on) View.INVISIBLE else View.VISIBLE }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Quick create")
            .setView(view)
            .setPositiveButton("Build it") { _, _ ->
                val said = text.text.toString().trim()
                if (said.length < 8) {
                    Toast.makeText(this, "Say a sentence or two about it first", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                lastSaid = said
                val body = JSONObject()
                body.put("text", said)
                body.put("instrumental", if (inst.isChecked) 1 else 0)
                body.put("explicit", if (explicit.isChecked) 1 else 0)
                val pct = if (inst.isChecked) 0.0 else (cover.text.toString().trim().toDoubleOrNull() ?: 0.0)
                body.put("cover_chance", Math.max(0.0, Math.min(100.0, pct)) / 100.0)
                mins.text.toString().trim().toDoubleOrNull()?.let { if (it > 0) body.put("minutes", it) }
                build(body)
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun build(body: JSONObject) {
        val view = layoutInflater.inflate(R.layout.dialog_working, null)
        val sub = view.findViewById<TextView>(R.id.w_sub)
        val dialog = AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setView(view)
            .setCancelable(false)
            .create()
        dialog.show()
        working = dialog
        out.text = ""
        val started = System.currentTimeMillis()
        val tick = object : Runnable {
            override fun run() {
                val s = (System.currentTimeMillis() - started) / 1000
                sub.text = if (s > 45) "Still going (${s}s). It waits its turn behind a song being planned."
                           else "Writing the channel. Half a minute or so. (${s}s)"
                if (working != null) main.postDelayed(this, 1000)
            }
        }
        main.post(tick)
        io.execute {
            try {
                ensureBase()
                val answer = Api.quickStation(body)
                main.post { stopWorking(); useDraft(answer) }
            } catch (e: Exception) {
                main.post { stopWorking(); out.text = why(e) }
            }
        }
    }

    private fun stopWorking() {
        working?.let { if (it.isShowing) it.dismiss() }
        working = null
    }

    override fun onDestroy() {
        stopWorking()
        super.onDestroy()
    }

    /** What came back goes into the boxes, so it can be read and changed before it is saved. */
    private fun useDraft(answer: JSONObject) {
        val st = answer.optJSONObject("station") ?: return
        draft = st
        draftName = st.optString("name")
        head.text = "NEW CHANNEL"
        fName.setText(st.optString("name"))
        fDesc.setText(st.optString("description"))
        fThemes.setText(joinArray(st.optJSONArray("themes"), ", "))
        fStyles.setText(joinArray(st.optJSONArray("style_prompts"), "\n"))
        fMood.setText(st.optString("mood"))
        fLength.setText(st.optInt("duration_s", 180).toString())
        fAhead.setText(st.optInt("keep_ahead", 2).toString())
        val male = st.opt("male_ratio")
        fMale.setText(if (male == null || male === JSONObject.NULL) "" else Math.round((male.toString().toDoubleOrNull() ?: 0.0) * 100).toString())
        val drafted = Station.from(st)
        fName.setText(drafted.name)
        draftName = drafted.name
        fSecond.setText(drafted.second)
        mix.set(Mix.of(drafted))
        fTopics.setText(drafted.list("custom_topics", "\n"))
        fWords.setText(drafted.list("custom_words", "\n"))
        fOwnThemes.setText(drafted.list("custom_themes", "\n"))
        writerId = drafted.str("writer_model")
        showWriter()
        swInst.isChecked = st.optInt("instrumental", 0) != 0
        swAuto.isChecked = st.optInt("auto_generate", 1) != 0
        swOn.isChecked = st.optInt("enabled", 1) != 0
        swLive.isChecked = st.optInt("live", 1) != 0     // a drafted channel is a new one: Live unless the draft says no
        color = st.optString("color").ifEmpty { "teal" }
        showColor()
        // quick create does not pick LoRAs today; if it ever does, show them instead of quietly writing over them
        st.optJSONObject("loras")?.takeIf { it.length() > 0 }?.let { startLoras(planOf(it)) }
        val notes = StringBuilder()
        val list = answer.optJSONArray("notes")
        if (list != null) for (i in 0 until list.length()) notes.append(list.optString(i)).append(" ")
        notes.append("Nothing is saved until you press SAVE.")
        out.text = notes.toString()
        findViewById<TextView>(R.id.counts).text =
            "Filled in below and NOT SAVED yet. Read it, change anything, then press SAVE to put it on the dial."
        findViewById<ScrollView>(R.id.scroller).smoothScrollTo(0, 0)
        Toast.makeText(this, "Channel written — press SAVE to keep it", Toast.LENGTH_LONG).show()
    }

    private fun joinArray(a: org.json.JSONArray?, separator: String): String {
        if (a == null) return ""
        val parts = ArrayList<String>(a.length())
        for (i in 0 until a.length()) a.optString(i).takeIf { it.isNotEmpty() }?.let { parts.add(it) }
        return parts.joinToString(separator)
    }

    // ---------------------------------------------------------------- saving
    private fun body(): JSONObject {
        // a drafted channel starts from everything quick create wrote (sound set, colour, swearing, replay), and
        // the boxes on this screen are laid over the top of it
        val j = draft?.let { JSONObject(it.toString()) } ?: JSONObject()
        station?.let { j.put("id", it.id) }
        if (draft != null && fName.text.toString().trim() != draftName) j.remove("id")  // a renamed channel gets its own folder
        val main = fName.text.toString().trim()
        val second = fSecond.text.toString().trim()
        val st = station
        if (st == null || main != st.name || second != st.second) {
            // the two names go back into the fields they came from; a new channel follows the ones already there
            val keys = if (st != null && st.second.isNotEmpty()) st.names.mainKey to st.names.secondKey else Names.convention(Keep.stations())
            if (favorites) j.put("name", main) else Names.put(j, main, second, keys)
        }
        j.put("description", fDesc.text.toString().trim())
        j.put("color", color)
        if (favorites) {
            j.put("enabled", if (swOn.isChecked) 1 else 0)
            j.put("live", if (swLive.isChecked) 1 else 0)
            return j
        }
        j.put("themes", fThemes.text.toString().trim())
        j.put("style_prompts", fStyles.text.toString().trim())
        j.put("mood", fMood.text.toString().trim())
        j.put("duration_s", fLength.text.toString().trim().toIntOrNull() ?: 300)
        j.put("keep_ahead", fAhead.text.toString().trim().toIntOrNull() ?: 4)
        j.put("auto_generate", if (swAuto.isChecked) 1 else 0)
        j.put("instrumental", if (swInst.isChecked) 1 else 0)
        j.put("enabled", if (swOn.isChecked) 1 else 0)
        j.put("live", if (swLive.isChecked) 1 else 0)
        val male = fMale.text.toString().trim()
        j.put("male_ratio", if (male.isEmpty()) "" else ((male.toDoubleOrNull() ?: 50.0) / 100.0))
        if (mix.touched) {          // a mix nobody moved is not written back
            mix.mix.put(j)
        }
        if (canWrite()) {
            j.put("custom_topics", lines(fTopics))
            j.put("custom_words", lines(fWords))
            j.put("custom_themes", lines(fOwnThemes))
            j.put("writer_model", writerId)
        }
        // the rows as {key: strength} (a two-half LoRA is one key or two); with no rows yet, what the channel had
        val loras = JSONObject()
        for ((k, v) in loraRows?.let { LoraMix.save(it) } ?: lorasIn) loras.put(k, v)
        j.put("loras", loras)
        j.put("cover_from", coverFrom)
        j.put("cover_pick", if (coverFrom.isEmpty()) "" else fCoverPick.text.toString().trim())
        j.put("lyrics_lock", if (swLock.isChecked) 1 else 0)
        j.put("lock_text", fLockText.text.toString())
        j.put("lock_shape", lockShape)
        return j
    }

    private fun save() {
        if (fName.text.toString().trim().isEmpty()) {
            Toast.makeText(this, "A name first", Toast.LENGTH_SHORT).show()
            return
        }
        if (coverFrom.isNotEmpty() && fCoverPick.text.toString().trim().isEmpty()) {
            Toast.makeText(this, "Say what to cover, or set Covers come from back to ITS OWN ACTS", Toast.LENGTH_LONG).show()
            return
        }
        if (swLock.isChecked && fLockText.text.toString().isBlank()) {
            Toast.makeText(this, "Paste the lyrics for Only these lyrics, or switch it off", Toast.LENGTH_LONG).show()
            return
        }
        out.text = "Saving…"
        val payload = body()
        val st = station
        val coversChanged = coverFrom.isNotEmpty() &&
            (st == null || st.str("cover_from") != coverFrom || st.str("cover_pick") != payload.optString("cover_pick"))
        io.execute {
            try {
                ensureBase()
                val saved = Api.saveStation(payload)
                main.post {
                    Toast.makeText(this, "${saved.name} saved", Toast.LENGTH_SHORT).show()
                    if (coversChanged) {
                        // stay a moment: show what the covers choice was read as
                        station = saved
                        out.text = "Saved. Reading what you typed for covers…"
                        loadCoverReading(saved.id)
                    } else finish()
                }
            } catch (e: Exception) {
                main.post { out.text = why(e) }
            }
        }
    }

    private fun makeOne() {
        val st = station ?: return
        out.text = "Asking for one more song…"
        io.execute {
            try {
                ensureBase()
                Api.generate(st.id)
                main.post { out.text = "It is being made now. It will turn up on ${st.name} when it is done." }
            } catch (e: Exception) {
                main.post { out.text = why(e) }
            }
        }
    }

    private fun askDelete() {
        val st = station ?: return
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Delete ${st.name}?")
            .setMessage("The channel goes. The songs it made stay where they are.")
            .setPositiveButton("Delete") { _, _ -> delete(st) }
            .setNegativeButton("Keep it", null)
            .show()
    }

    private fun delete(st: Station) {
        out.text = "Deleting…"
        io.execute {
            try {
                ensureBase()
                Api.deleteStation(st.id)
                main.post {
                    Toast.makeText(this, "${st.name} is gone", Toast.LENGTH_SHORT).show()
                    finish()
                }
            } catch (e: Exception) {
                main.post { out.text = why(e) }
            }
        }
    }

    private fun ensureBase() {
        if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
    }

    override fun why(e: Exception): String = when {
        e is Api.AuthNeeded -> "Sign in first: More, then Settings."
        e is Api.Unreachable -> "Cannot reach 10FWD."
        (e.message ?: "").contains("admin", true) -> "Only an admin can change channels. Sign in as one under More, Settings."
        else -> e.message ?: "That did not work"
    }
}
