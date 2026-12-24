package org.tenforward.radio

import android.Manifest
import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.LayoutInflater
import android.view.View
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.Toast
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import com.google.common.util.concurrent.ListenableFuture
import java.util.concurrent.Executors

/** What every screen with the player bar on it shares: the bar, the full player, the bottom sheet, and what they do. */
abstract class Host : Activity(), Radio.Listener {
    private companion object { const val ASK_STORAGE = 2 }

    /** Every channel the computer sent, hidden ones too: something hidden can still be playing. */
    var stations: List<Station> = emptyList()
        protected set
    val main = Handler(Looper.getMainLooper())
    private val pool = Executors.newFixedThreadPool(4)
    protected lateinit var mini: MiniPlayer
    lateinit var player: PlayerPanel
        protected set
    lateinit var sheet: Sheet
        protected set
    val songActions by lazy { SongActions(this) }
    private var controllerFuture: ListenableFuture<MediaController>? = null
    protected var visible = false
        private set
    private var saveWhenAllowed: Song? = null

    fun station(id: String?): Station? = if (id.isNullOrEmpty()) null else stations.firstOrNull { it.id == id }

    /** The channel the radio is on, or was on last. One hidden on this phone only counts while it is playing. */
    fun tuned(): Station? {
        val hidden = Prefs.hidden
        return station(Radio.stationId)?.takeIf { it.id !in hidden || Radio.song != null }
            ?: station(Prefs.lastStation)?.takeIf { it.id !in hidden } ?: stations.shown().firstOrNull()
    }

    // ---------------------------------------------------------------- playing
    fun play(st: Station) = service { it.tune(st) }

    /** The service is created by the media session connection; tapping before that is rare but possible. */
    fun service(action: (PlaybackService) -> Unit) {
        PlaybackService.instance?.let { action(it); return }
        try {
            startService(Intent(this, PlaybackService::class.java))
        } catch (e: Exception) {
            ErrorLog.note("player", "the player would not start", e)
        }
        main.postDelayed({
            val late = PlaybackService.instance
            if (late != null) action(late) else toast("The player is still starting")
        }, 700)
    }

    fun playPause() {
        if (Radio.song != null) return service { it.playPause() }
        val st = tuned()
        if (st != null) play(st) else toast("Pick a channel")
    }

    // ---------------------------------------------------------------- the computer
    fun alive(): Boolean = !isFinishing && !isDestroyed

    /** Ask the computer something off the main thread; the answer (or the trouble) comes back on it. */
    fun <T> work(ask: () -> T, bad: (Exception) -> Unit = { toast(why(it), long = true) }, ok: (T) -> Unit) {
        if (pool.isShutdown) return
        pool.execute {
            try {
                if (Api.base == null && Api.resolve(true) == null) throw Api.Unreachable()
                val got = ask()
                main.post { if (alive()) ok(got) }
            } catch (e: Exception) {
                main.post { if (alive()) bad(e) }
            }
        }
    }

    /** Work that needs only the phone. */
    fun <T> local(ask: () -> T, ok: (T) -> Unit) {
        if (pool.isShutdown) return
        pool.execute {
            val got = try {
                ask()
            } catch (e: Exception) {
                ErrorLog.note("app", "could not read from the phone", e)
                return@execute
            }
            main.post { if (alive()) ok(got) }
        }
    }

    open fun why(e: Exception): String = when (e) {
        is Api.Unreachable -> "Can't reach Ten Forward right now."
        is Api.AuthNeeded -> "Sign in first: More, then Settings."
        is Api.TimedOut -> "Ten Forward took too long to answer. It may still finish: look in the Queue in a few minutes before trying again."
        else -> e.message?.takeIf { it.isNotBlank() } ?: "Something went wrong."
    }

    // ---------------------------------------------------------------- coming and going
    override fun onStart() {
        super.onStart()
        visible = true
        try {
            controllerFuture = MediaController.Builder(this, SessionToken(this, ComponentName(this, PlaybackService::class.java))).buildAsync()
                .also { f -> f.addListener({ try { f.get(); onRadio() } catch (e: Exception) { /* the player starts on the first tap instead */ } }, ContextCompat.getMainExecutor(this)) }
        } catch (e: Exception) {
            ErrorLog.note("player", "could not connect to the player", e)
        }
        Radio.add(this)
        onRadio()
        main.post(ticker)
    }

    override fun onStop() {
        visible = false
        main.removeCallbacks(ticker)
        Radio.remove(this)
        controllerFuture?.let { MediaController.releaseFuture(it) }
        controllerFuture = null
        super.onStop()
    }

    override fun onDestroy() {
        main.removeCallbacks(ticker)
        pool.shutdown()
        super.onDestroy()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        Screen.keep(this, hasFocus)
    }

    /** One second at a time while the screen is on: where the song has got to. */
    private val ticker = object : Runnable {
        override fun run() {
            main.removeCallbacks(this)
            if (!visible) return
            player.tick()
            main.postDelayed(this, 1000)
        }
    }

    override fun onRadio() {
        mini.draw()
        player.draw()
    }

    // ---------------------------------------------------------------- saving a song to the phone
    fun download(song: Song) {
        if (Build.VERSION.SDK_INT < 29 && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            saveWhenAllowed = song
            requestPermissions(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), ASK_STORAGE)
            return
        }
        toast("Saving \"${song.title}\"…")
        work({
            if (Downloads.uri(this, song.id) != null) "already" else Downloads.save(this, song)
        }, bad = { e ->
            ErrorLog.note("download", "could not save \"${song.title}\"", e)
            toast("Could not save it: ${e.message ?: why(e)}", long = true)
        }) { where -> toast(if (where == "already") "It is already on this phone" else "Saved to $where", long = true) }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, results)
        if (requestCode != ASK_STORAGE) return
        val song = saveWhenAllowed
        saveWhenAllowed = null
        if (results.isEmpty() || results[0] != PackageManager.PERMISSION_GRANTED) toast("Android has to allow saving to Music first", long = true)
        else if (song != null) download(song)
    }

    // ---------------------------------------------------------------- small things
    fun toast(text: String, long: Boolean = false) = Toast.makeText(this, text, if (long) Toast.LENGTH_LONG else Toast.LENGTH_SHORT).show()

    fun hideKeyboard() {
        val v = currentFocus ?: return
        (getSystemService(INPUT_METHOD_SERVICE) as android.view.inputmethod.InputMethodManager).hideSoftInputFromWindow(v.windowToken, 0)
        v.clearFocus()
    }
}

/**
 * A screen of its own (Settings, Queue, Problems, the channel editor) with the player bar under it. The full player
 * opens over the screen, not instead of it, so nothing half typed is lost.
 */
abstract class BarActivity : Host() {
    override fun setContentView(layout: Int) {
        val inside = LayoutInflater.from(this).inflate(layout, null)
        stations = Keep.stations()
        mini = MiniPlayer(this)
        player = PlayerPanel(this)
        sheet = Sheet(this)
        val column = Ui.col(this)
        column.addView(inside, LinearLayout.LayoutParams(Ui.MATCH, 0, 1f))
        column.addView(mini.view, Ui.lp(this, top = 4, bottom = 8).apply { marginStart = Ui.dp(this@BarActivity, 14); marginEnd = Ui.dp(this@BarActivity, 14) })
        val root = FrameLayout(this)
        root.setBackgroundColor(getColor(R.color.bg))
        root.addView(column, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        player.build(resources.configuration.orientation == android.content.res.Configuration.ORIENTATION_LANDSCAPE)
        root.addView(player.view, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        root.addView(sheet.view, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        setContentView(root)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val i = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            v.setPadding(i.left, i.top, i.right, i.bottom)
            // while typing the room above the keyboard belongs to the form
            mini.view.visibility = if (insets.isVisible(WindowInsetsCompat.Type.ime())) View.GONE else View.VISIBLE
            WindowInsetsCompat.CONSUMED
        }
    }

    override fun onStart() {
        stations = Keep.stations()
        super.onStart()
    }

    override fun onSaveInstanceState(out: Bundle) {
        super.onSaveInstanceState(out)
        out.putBoolean("bar_player", player.isOpen)
    }

    override fun onRestoreInstanceState(b: Bundle) {
        super.onRestoreInstanceState(b)
        if (b.getBoolean("bar_player")) player.open()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        when {
            sheet.isOpen -> sheet.close()
            player.isOpen -> player.close()
            else -> @Suppress("DEPRECATION") super.onBackPressed()
        }
    }
}
