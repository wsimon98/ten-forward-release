package org.tenforward.radio

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Make a song (server 1.12): one song now, on the channel you pick.
 *
 *   words  MY LYRICS (sung as written) or WRITE THEM FOR ME (the channel's own writer; PREVIEW LYRICS fetches them
 *          first so they can be read and changed, and then they go up as your lyrics)
 *   sound  the prompt the channel would randomly use for this song, typed into the box; change it freely.
 *          NEW RANDOM rolls another, USE AS-IS puts the channel's back after an edit
 *   singer any / male / female
 *
 * Every call runs on `io`; anything that comes back after the screen has gone is dropped (see alive()).
 */
class MakeSongActivity : Activity() {

    companion object {
        const val EXTRA_STATION = "station_id"
        private const val OFFLINE = "Cannot reach 10FWD. Is the computer on? Check the addresses under the gear on the first screen."

        fun open(ctx: Context, stationId: String? = null) {
            val i = Intent(ctx, MakeSongActivity::class.java)
            if (!stationId.isNullOrEmpty()) i.putExtra(EXTRA_STATION, stationId)
            ctx.startActivity(i)
        }

        /** Favorites only holds hearted songs: the server refuses to make one there (409). */
        fun canMake(st: Station): Boolean = st.id != "favorites" && st.str("kind") != "favorites" && st.id != "all"
    }

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private lateinit var btnChannel: TextView
    private lateinit var btnMine: TextView
    private lateinit var btnWrite: TextView
    private lateinit var panelMine: View
    private lateinit var panelWrite: View
    private lateinit var fLyrics: EditText
    private lateinit var fTitle: EditText
    private lateinit var fTopic: EditText
    private lateinit var btnPreview: TextView
    private lateinit var fPreview: EditText
    private lateinit var btnDropPreview: TextView
    private lateinit var fStyle: EditText
    private lateinit var styleHint: TextView
    private lateinit var btnReroll: TextView
    private lateinit var btnAsIs: TextView
    private lateinit var btnAny: TextView
    private lateinit var btnMale: TextView
    private lateinit var btnFemale: TextView
    private lateinit var btnMake: TextView
    private lateinit var busy: View
    private lateinit var busyText: TextView
    private lateinit var msg: TextView
    private lateinit var done: View

    private var channels: List<Station> = emptyList()
    private var channel: Station? = null
    private var wantId: String = ""
    private var mine = true                 // MY LYRICS, else WRITE THEM FOR ME
    private var singer: String? = null      // null = any
    private var assigned: String = ""       // the sound the channel gave, for USE AS-IS
    private var previewTitle: String = ""
    private var working = false
    private var planTicket = 0              // only the newest sound plan may fill the box
    private var settingStyle = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Prefs.init(this)
        ErrorLog.init(this)
        setContentView(R.layout.activity_make_song)
        Screen.full(this)

        btnChannel = findViewById(R.id.btn_channel)
        btnMine = findViewById(R.id.btn_mine)
        btnWrite = findViewById(R.id.btn_write)
        panelMine = findViewById(R.id.panel_mine)
        panelWrite = findViewById(R.id.panel_write)
        fLyrics = findViewById(R.id.f_lyrics)
        fTitle = findViewById(R.id.f_title)
        fTopic = findViewById(R.id.f_topic)
        btnPreview = findViewById(R.id.btn_preview)
        fPreview = findViewById(R.id.f_preview)
        btnDropPreview = findViewById(R.id.btn_drop_preview)
        fStyle = findViewById(R.id.f_style)
        styleHint = findViewById(R.id.style_hint)
        btnReroll = findViewById(R.id.btn_reroll)
        btnAsIs = findViewById(R.id.btn_asis)
        btnAny = findViewById(R.id.btn_any)
        btnMale = findViewById(R.id.btn_male)
        btnFemale = findViewById(R.id.btn_female)
        btnMake = findViewById(R.id.btn_make)
        busy = findViewById(R.id.busy)
        busyText = findViewById(R.id.busy_text)
        msg = findViewById(R.id.msg)
        done = findViewById(R.id.done)

        wantId = savedInstanceState?.getString("channel") ?: intent.getStringExtra(EXTRA_STATION) ?: Radio.stationId ?: Prefs.lastStation
        mine = savedInstanceState?.getBoolean("mine", true) ?: true
        singer = savedInstanceState?.getString("singer")
        assigned = savedInstanceState?.getString("assigned") ?: ""
        previewTitle = savedInstanceState?.getString("preview_title") ?: ""

        findViewById<View>(R.id.btn_close).setOnClickListener { finish() }
        btnChannel.setOnClickListener { pickChannel() }
        btnMine.setOnClickListener { mine = true; drawMode() }
        btnWrite.setOnClickListener { mine = false; drawMode() }
        btnPreview.setOnClickListener { preview() }
        btnDropPreview.setOnClickListener {
            fPreview.setText("")
            previewTitle = ""
            drawPreview()
        }
        btnReroll.setOnClickListener { planSound() }
        btnAsIs.setOnClickListener {
            if (assigned.isEmpty()) planSound()
            else {
                setStyle(assigned)
                Toast.makeText(this, "The channel's sound, as it gave it", Toast.LENGTH_SHORT).show()
            }
        }
        btnAny.setOnClickListener { pickSinger(null) }
        btnMale.setOnClickListener { pickSinger("male") }
        btnFemale.setOnClickListener { pickSinger("female") }
        btnMake.setOnClickListener { make() }
        findViewById<View>(R.id.btn_see).setOnClickListener { QueueActivity.open(this) }
        fStyle.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) { if (!settingStyle) drawStyleHint() }
        })

        drawMode()
        drawSinger()
        drawPreview()
        drawStyleHint()
        // the channels as last seen, so the picker works before the computer answers
        showChannels(Keep.stations(), planIfEmpty = false)
        loadChannels()
    }

    override fun onSaveInstanceState(out: Bundle) {
        super.onSaveInstanceState(out)
        channel?.let { out.putString("channel", it.id) }
        out.putBoolean("mine", mine)
        singer?.let { out.putString("singer", it) }
        out.putString("assigned", assigned)
        out.putString("preview_title", previewTitle)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        Screen.keep(this, hasFocus)
    }

    override fun onDestroy() {
        main.removeCallbacksAndMessages(null)
        io.shutdown()
        super.onDestroy()
    }

    private fun alive(): Boolean = !isFinishing && !isDestroyed

    private fun post(block: () -> Unit) {
        main.post { if (alive()) block() }
    }

    // ------------------------------------------------------------------ channels
    private fun loadChannels() {
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val sts = Api.stations()
                post { showChannels(sts, planIfEmpty = true) }
            } catch (e: Exception) {
                post {
                    if (channels.isEmpty()) btnChannel.text = "No channels yet"
                    msg.text = why(e)
                }
            }
        }
    }

    private fun showChannels(all: List<Station>, planIfEmpty: Boolean) {
        val list = all.filter { canMake(it) }
        if (list.isEmpty()) return
        channels = list
        val keep = channel?.id ?: wantId
        val pick = list.firstOrNull { it.id == keep } ?: list.first()
        val changed = channel?.id != pick.id
        channel = pick
        drawChannel()
        // fill the sound box from the channel, but never over something typed by hand
        val now = fStyle.text.toString().trim()
        if (planIfEmpty && (now.isEmpty() || (changed && now == assigned.trim()))) planSound()
    }

    private fun drawChannel() {
        val st = channel ?: return
        btnChannel.text = st.name.uppercase()
        btnChannel.setTextColor(Lcars.color(this, st.color))
    }

    private fun pickChannel() {
        if (channels.isEmpty()) {
            loadChannels()
            Toast.makeText(this, "Still asking for the channels", Toast.LENGTH_SHORT).show()
            return
        }
        val names = channels.map { it.name }.toTypedArray()
        val at = channels.indexOfFirst { it.id == channel?.id }
        AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
            .setTitle("Which channel?")
            .setSingleChoiceItems(names, at) { d, which ->
                d.dismiss()
                val st = channels.getOrNull(which) ?: return@setSingleChoiceItems
                if (st.id != channel?.id) {
                    channel = st
                    drawChannel()
                    planSound()      // every channel has its own sounds
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    // ------------------------------------------------------------------ words
    private fun drawMode() {
        btnMine.alpha = if (mine) 1f else 0.45f
        btnWrite.alpha = if (mine) 0.45f else 1f
        btnMine.text = if (mine) "● MY LYRICS" else "MY LYRICS"
        btnWrite.text = if (mine) "WRITE THEM FOR ME" else "● WRITE THEM FOR ME"
        panelMine.visibility = if (mine) View.VISIBLE else View.GONE
        panelWrite.visibility = if (mine) View.GONE else View.VISIBLE
    }

    private fun drawPreview() {
        val has = fPreview.text?.isNotBlank() == true
        fPreview.visibility = if (has) View.VISIBLE else View.GONE
        btnDropPreview.visibility = if (has) View.VISIBLE else View.GONE
        btnPreview.text = if (has) "WRITE DIFFERENT ONES" else "PREVIEW LYRICS"
    }

    private fun preview() {
        val st = channel ?: return noChannel()
        if (working) return
        val topic = fTopic.text.toString().trim()
        val sound = fStyle.text.toString().trim()
        val who = singer
        setBusy("The channel is writing the words. This takes a few minutes; leave the screen on.")
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val j = Api.plan(st.id, who, lyrics = true, topic = topic, style = sound)
                post {
                    setBusy(null)
                    val words = j.optString("lyrics")
                    if (words.isBlank()) {
                        msg.text = "The channel wrote nothing this time. Try again."
                    } else {
                        fPreview.setText(words)
                        previewTitle = j.optString("title")
                        msg.text = (if (previewTitle.isNotEmpty()) "\"$previewTitle\" — " else "") +
                            (if (j.optBoolean("locked")) "this channel only sings its locked lyrics, put together a new way. " else "") +
                            "Change anything you like, then MAKE IT."
                        if (sound.isEmpty()) setStyle(j.optString("style"), assignedToo = true)
                    }
                    drawPreview()
                }
            } catch (e: Exception) {
                post { setBusy(null); msg.text = why(e) }
            }
        }
    }

    // ------------------------------------------------------------------ sound and singer
    private fun setStyle(text: String, assignedToo: Boolean = false) {
        if (assignedToo) assigned = text
        settingStyle = true
        fStyle.setText(text)
        settingStyle = false
        drawStyleHint()
    }

    private fun drawStyleHint() {
        val now = fStyle.text.toString().trim()
        styleHint.text = when {
            now.isEmpty() -> "Empty: the channel picks its own sound when the song is made."
            assigned.isNotEmpty() && now == assigned.trim() -> "The channel's sound for this song. Change it to make it yours."
            else -> "Your own sound: sung exactly as typed" + (if (singer != null) " (the singer you picked is written in if it names no voice)." else ".")
        }
    }

    /** The sound the channel would randomly use now (quick: no words are written). */
    private fun planSound() {
        val st = channel ?: return noChannel()
        val ticket = ++planTicket
        val who = singer
        styleHint.text = "Asking the channel for a sound…"
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val j = Api.plan(st.id, who, lyrics = false)
                post {
                    if (ticket != planTicket) return@post
                    setStyle(j.optString("style"), assignedToo = true)
                }
            } catch (e: Exception) {
                post {
                    if (ticket != planTicket) return@post
                    drawStyleHint()
                    msg.text = "Could not get the channel's sound: " + why(e)
                }
            }
        }
    }

    private fun pickSinger(who: String?) {
        if (singer == who) return
        singer = who
        drawSinger()
        // the channel's own prompt is rolled again for that voice; a prompt typed by hand is left alone
        val now = fStyle.text.toString().trim()
        if (now.isEmpty() || now == assigned.trim()) planSound() else drawStyleHint()
    }

    private fun drawSinger() {
        for ((b, v) in listOf(btnAny to null, btnMale to "male", btnFemale to "female")) {
            b.alpha = if (singer == v) 1f else 0.45f
        }
        btnAny.text = if (singer == null) "● ANY" else "ANY"
        btnMale.text = if (singer == "male") "● MALE" else "MALE"
        btnFemale.text = if (singer == "female") "● FEMALE" else "FEMALE"
    }

    // ------------------------------------------------------------------ send
    private fun make() {
        val st = channel ?: return noChannel()
        if (working) return
        val body = JSONObject()
        val writing: Boolean
        if (mine) {
            val words = fLyrics.text.toString().trim()
            if (words.isEmpty()) {
                msg.text = "Type or paste your lyrics first, or switch to WRITE THEM FOR ME."
                fLyrics.requestFocus()
                return
            }
            body.put("lyrics", words)
            fTitle.text.toString().trim().takeIf { it.isNotEmpty() }?.let { body.put("title", it) }
            writing = false
        } else {
            val words = fPreview.text.toString().trim()
            if (words.isNotEmpty()) {
                body.put("lyrics", words)          // previewed (and maybe changed): sung as his lyrics now
                if (previewTitle.isNotEmpty()) body.put("title", previewTitle)
                writing = false
            } else {
                body.put("write", true)
                fTopic.text.toString().trim().takeIf { it.isNotEmpty() }?.let { body.put("topic", it) }
                writing = true
            }
        }
        fStyle.text.toString().trim().takeIf { it.isNotEmpty() }?.let { body.put("style", it) }
        singer?.let { body.put("singer", it) }
        done.visibility = View.GONE
        setBusy(if (writing) "The channel is writing the words, then the song goes in the line. A few minutes; leave the screen on."
                else "Sending it to the line…")
        io.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val j = Api.makeSong(st.id, body)
                post {
                    setBusy(null)
                    msg.text = ""
                    showDone(st, j)
                    Toast.makeText(this, "Queued on ${st.name}", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                post { setBusy(null); msg.text = why(e) }
            }
        }
    }

    private fun showDone(st: Station, j: JSONObject) {
        val title = j.optString("title").ifEmpty { "Your song" }
        val ahead = j.optJSONArray("jobs")?.length() ?: 1
        findViewById<TextView>(R.id.done_head).text = if (ahead > 1) "QUEUED · $ahead SONGS" else "QUEUED"
        findViewById<TextView>(R.id.done_title).text = title
        findViewById<TextView>(R.id.done_sub).text =
            "On ${st.name}. It is made next (a few minutes) and then plays on that channel.\nSound: " + j.optString("style")
        done.visibility = View.VISIBLE
        val scroll = findViewById<android.widget.ScrollView>(R.id.scroll)
        scroll.post { scroll.smoothScrollTo(0, done.bottom) }
    }

    // ------------------------------------------------------------------ small things
    private fun setBusy(text: String?) {
        working = text != null
        busy.visibility = if (working) View.VISIBLE else View.GONE
        busyText.text = text ?: ""
        for (b in listOf(btnMake, btnPreview, btnChannel, btnMine, btnWrite)) b.isEnabled = !working
        btnMake.alpha = if (working) 0.4f else 1f
        btnPreview.alpha = if (working) 0.4f else 1f
        if (working) msg.text = ""
    }

    private fun noChannel() {
        msg.text = "Pick a channel first."
    }

    private fun why(e: Exception): String = when (e) {
        is Api.Unreachable -> OFFLINE
        is Api.AuthNeeded -> "Sign in first: open the gear on the first screen."
        is Api.TimedOut -> "10FWD took too long to answer. It may still finish: look in the LINE in a few minutes before trying again."
        else -> e.message?.takeIf { it.isNotBlank() } ?: "Something went wrong."
    }
}
