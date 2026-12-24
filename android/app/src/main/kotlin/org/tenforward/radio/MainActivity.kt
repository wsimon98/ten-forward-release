package org.tenforward.radio

import android.Manifest
import android.app.SearchManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.os.Build
import android.os.Bundle
import android.provider.MediaStore
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import java.util.concurrent.Executors

/**
 * App 2.0: five tabs (Radio, Channels, Library, Create, More) with what is playing in a bar above them.
 *
 * The frame is built in code rather than in layout files, so there is no second landscape layout to fall out of
 * step with it. Turning the phone re-arranges the same views (relayout), so a form being filled in and a tune
 * being hummed both survive. If Android rebuilds the screen from nothing, onSaveInstanceState brings it back to
 * the same tab, channel and text.
 */
class MainActivity : Host(), Watch.Listener {

    enum class Tab(val label: String) { RADIO("Radio"), CHANNELS("Channels"), LIBRARY("Library"), CREATE("Create"), MORE("More") }

    /** One screen: a view, and a chance to redraw when the channels or the song on the air change. */
    interface Page {
        val view: View
        fun onStations() {}
        fun onRadio() {}
        fun close() {}
    }

    companion object {
        /** Put on the intent by the "your channel is ready" notification: tune to it once the list is in. */
        const val EXTRA_TUNE = "tune_station"
        private const val EXTRA_SONGS = "see_songs"
        private const val EXTRA_SHELF = "see_shelf"
        private const val ASK_NOTIFICATIONS = 1
        const val FORMS = "forms"
        const val ASK_MIC = 41
        const val PICK_FILE = 42

        private fun go(c: Context) = Intent(c, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)

        fun openSongs(c: Context, stationId: String) = c.startActivity(go(c).putExtra(EXTRA_SONGS, stationId))
        fun openShelf(c: Context, shelf: Shelf) = c.startActivity(go(c).putExtra(EXTRA_SHELF, shelf.name))
    }

    private val updates = Executors.newSingleThreadExecutor()

    private var tab = Tab.RADIO
    private var channelOpen: String? = null
    private var shelfOpen: Shelf? = null
    private var pages = HashMap<Tab, Page>()
    private var inner: SongListPage? = null         // the open channel or shelf, over its tab

    private lateinit var root: FrameLayout
    private lateinit var body: FrameLayout          // re-used when the phone is turned; the page lives in here
    private lateinit var heading: TextView
    private lateinit var chip: TextView
    private lateinit var notice: LinearLayout
    private lateinit var noticeText: TextView
    private lateinit var noticeButton: TextView
    private lateinit var building: TextView
    private var tabButtons = ArrayList<TextView>()
    val channelActions by lazy { ChannelActions(this) }

    private var retryRun: Runnable? = null
    private var askedAboutUpdate = false
    private var tuneWhenLoaded: String? = null
    private var saidBeforeLoaded: String? = null
    private var chipText = "…"
    private var chipColor = R.color.lav
    private var forms: Bundle? = null       // what was typed under Create before Android rebuilt the screen

    // ---------------------------------------------------------------- starting
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Prefs.init(this)
        ErrorLog.init(this)
        Keep.init(this)
        stations = Keep.stations()      // the channels as last seen, before the computer has answered

        savedInstanceState?.let { b ->
            tab = Tab.values().getOrElse(b.getInt("tab")) { Tab.RADIO }
            channelOpen = b.getString("channel")
            forms = b.getBundle(FORMS)
            shelfOpen = b.getString("shelf")?.let { n -> Shelf.values().firstOrNull { it.name == n } }
        }
        root = FrameLayout(this)
        root.setBackgroundColor(getColor(R.color.bg))
        setContentView(root)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val i = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            v.setPadding(i.left, i.top, i.right, i.bottom)
            WindowInsetsCompat.CONSUMED
        }
        Screen.full(this)
        body = FrameLayout(this)
        player = PlayerPanel(this)
        sheet = Sheet(this)
        relayout()
        show()
        if (savedInstanceState?.getBoolean("player") == true) player.open()

        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), ASK_NOTIFICATIONS)
        if (savedInstanceState == null) follow(intent)
    }

    override fun onSaveInstanceState(out: Bundle) {
        super.onSaveInstanceState(out)
        out.putInt("tab", tab.ordinal)
        out.putString("channel", channelOpen)
        out.putString("shelf", shelfOpen?.name)
        out.putBoolean("player", player.isOpen)
        createPage()?.save(out) ?: forms?.let { out.putBundle(FORMS, it) }
    }

    private fun createPage(): CreatePage? = pages[Tab.CREATE] as? CreatePage

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        follow(intent)
    }

    /** Where another screen or a notification asked to go. Each request is followed once. */
    private fun follow(from: Intent?) {
        from ?: return
        if (from.action == MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH) {
            from.action = null
            playByName(from.getStringExtra(SearchManager.QUERY)?.trim() ?: "")
        }
        from.getStringExtra(EXTRA_TUNE)?.let { id ->
            from.removeExtra(EXTRA_TUNE)
            val known = station(id)
            if (known != null) play(known) else tuneWhenLoaded = id
        }
        from.getStringExtra(EXTRA_SONGS)?.let { from.removeExtra(EXTRA_SONGS); openChannel(it) }
        from.getStringExtra(EXTRA_SHELF)?.let { n ->
            from.removeExtra(EXTRA_SHELF)
            Shelf.values().firstOrNull { it.name == n }?.let { openShelf(it) }
        }
    }

    private fun wide() = resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        sheet.close()
        relayout()
        // pages that lay themselves out by the shape of the screen are drawn again; the forms are kept as they are
        inner?.close()
        inner = null
        for (t in listOf(Tab.RADIO, Tab.CHANNELS, Tab.LIBRARY, Tab.MORE)) pages.remove(t)?.close()
        show()
        Screen.full(this)
    }

    // ---------------------------------------------------------------- the frame
    /** Everything around the page. Upright: heading, page, player bar, tabs. On its side the tabs go down the left. */
    private fun relayout() {
        if (wide()) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)     // in a cradle: stays on
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val wasOpen = player.isOpen
        root.removeAllViews()
        (body.parent as? ViewGroup)?.removeView(body)

        // the heading bar
        val head = Ui.row(this)
        head.setPadding(Ui.dp(this, 14), Ui.dp(this, 10), Ui.dp(this, 14), Ui.dp(this, 6))
        head.addView(View(this).apply { background = Ui.block(this@MainActivity, getColor(R.color.orange), 22, 0, 0, 22) }, Ui.lp(this, if (wide()) 30 else 54, 44))
        heading = Ui.head(this, "", 26f, R.color.orange).apply {
            letterSpacing = 0.03f
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
            gravity = Gravity.CENTER_VERTICAL
            ViewCompat.setAccessibilityHeading(this, true)
        }
        head.addView(heading, Ui.share(this, 1f, 44, 8))
        chip = Ui.button(this, "", R.color.lav, R.color.bg, 14f, 0, 44) { chipTapped() }
        head.addView(chip, Ui.lp(this, Ui.WRAP, 44, start = 6))

        // what is wrong, with a way out of it
        notice = Ui.row(this)
        notice.background = Ui.block(this, getColor(R.color.panel2), 14)
        notice.setPadding(Ui.dp(this, 14), Ui.dp(this, 8), Ui.dp(this, 8), Ui.dp(this, 8))
        noticeText = Ui.text(this, "", 13.5f, R.color.peach)
        noticeButton = Ui.button(this, "RETRY", R.color.orange, R.color.bg) { }
        notice.addView(noticeText, Ui.share(this, 1f))
        notice.addView(noticeButton, Ui.lp(this, Ui.WRAP, start = 8))
        notice.visibility = View.GONE

        building = Ui.text(this, "", 13f, R.color.gold)
        building.background = Ui.block(this, getColor(R.color.panel), 14)
        building.setPadding(Ui.dp(this, 14), Ui.dp(this, 8), Ui.dp(this, 14), Ui.dp(this, 8))
        if (wide()) building.maxLines = 1

        mini = MiniPlayer(this)
        tabButtons = ArrayList()
        for (t in Tab.values()) tabButtons.add(Ui.button(this, t.label.uppercase(), R.color.panel2, R.color.ink, 15f, 14, 52) { tapTab(t) }.apply {
            setPadding(Ui.dp(this@MainActivity, 2), 0, Ui.dp(this@MainActivity, 2), 0)
            maxLines = 1
        })

        fun side(v: LinearLayout.LayoutParams) = v.apply { marginStart = Ui.dp(this@MainActivity, 14); marginEnd = Ui.dp(this@MainActivity, 14) }
        val column = Ui.col(this)
        column.addView(head)
        column.addView(notice, side(Ui.lp(this, bottom = 6)))
        column.addView(building, side(Ui.lp(this, bottom = 6)))
        column.addView(body, LinearLayout.LayoutParams(Ui.MATCH, 0, 1f))
        column.addView(mini.view, side(Ui.lp(this, top = 2, bottom = 8)))
        if (wide()) {
            val rail = Ui.col(this)
            rail.setPadding(Ui.dp(this, 10), Ui.dp(this, 10), 0, Ui.dp(this, 8))
            tabButtons.forEachIndexed { i, b ->
                b.minHeight = 0
                rail.addView(b, LinearLayout.LayoutParams(Ui.MATCH, 0, 1f).apply { if (i > 0) topMargin = Ui.dp(this@MainActivity, 4) })
            }
            val across = LinearLayout(this)
            across.addView(rail, LinearLayout.LayoutParams(Ui.dp(this, 100), Ui.MATCH))
            across.addView(column, LinearLayout.LayoutParams(0, Ui.MATCH, 1f))
            root.addView(across, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        } else {
            val bar = Ui.row(this)
            bar.setPadding(Ui.dp(this, 10), 0, Ui.dp(this, 10), Ui.dp(this, 10))
            tabButtons.forEachIndexed { i, b -> bar.addView(b, Ui.share(this, 1f, start = if (i > 0) 4 else 0)) }
            column.addView(bar)
            root.addView(column, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        }
        player.build(wide())
        root.addView(player.view, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        root.addView(sheet.view, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        if (wasOpen) player.open()
        drawNotice()
        onBuilding()
        drawHead()
        mini.draw()
    }

    private fun tapTab(t: Tab) {
        channelOpen = null
        shelfOpen = null
        tab = t
        show()
    }

    /** Put the right page in the frame for the tab, and the open channel or shelf over it. */
    private fun show() {
        val want: Any? = when (tab) { Tab.CHANNELS -> channelOpen; Tab.LIBRARY -> shelfOpen; else -> null }
        if (inner != null && inner?.key != want) {
            inner?.close()
            inner = null
        }
        val page: Page = if (want != null) inner ?: SongListPage(this, if (want is Shelf) Source.OfShelf(want) else Source.Channel(want as String)).also { inner = it }
        else pages.getOrPut(tab) {
            when (tab) {
                Tab.RADIO -> RadioPage(this, wide())
                Tab.CHANNELS -> ChannelsPage(this)
                Tab.LIBRARY -> LibraryPage(this)
                Tab.CREATE -> CreatePage(this).also { p -> forms?.let { p.restore(it) }; forms = null }
                Tab.MORE -> MorePage(this)
            }
        }
        if (body.childCount != 1 || body.getChildAt(0) !== page.view) {
            hideKeyboard()
            if (tab != Tab.CREATE) createPage()?.leave()
            body.removeAllViews()
            (page.view.parent as? ViewGroup)?.removeView(page.view)
            body.addView(page.view, FrameLayout.LayoutParams(Ui.MATCH, Ui.MATCH))
        }
        page.onStations()
        page.onRadio()
        drawHead()
    }

    private fun current(): Page? = inner ?: pages[tab]

    private fun drawHead() {
        val open = channelOpen?.takeIf { tab == Tab.CHANNELS }?.let { station(it)?.name ?: "Channel" } ?: shelfOpen?.takeIf { tab == Tab.LIBRARY }?.label
        heading.text = (open ?: if (tab == Tab.RADIO) "Ten Forward" else tab.label).uppercase()
        chip.text = if (open != null) "BACK" else chipText
        val color = if (open != null) R.color.blue else chipColor
        chip.background = Ui.touch(Ui.block(this, getColor(color), 0, 18, 18, 0))
        chip.contentDescription = if (open != null) "Back" else "Connection: $chipText. Tap to check again."
        tabButtons.forEachIndexed { i, b ->
            val on = i == tab.ordinal
            Ui.repaint(b, if (on) R.color.orange else R.color.panel2, if (on) R.color.bg else R.color.ink, 14)
            b.isSelected = on
        }
    }

    private fun chipTapped() {
        if ((tab == Tab.CHANNELS && channelOpen != null) || (tab == Tab.LIBRARY && shelfOpen != null)) goBack()
        else if (chipText == "SIGN IN") openSettings()
        else {
            toast("Checking the connection")
            refresh()
        }
    }

    private fun goBack() {
        if (tab == Tab.CHANNELS) channelOpen = null else shelfOpen = null
        show()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        when {
            sheet.isOpen -> sheet.close()
            player.isOpen -> player.close()
            tab == Tab.CHANNELS && channelOpen != null || tab == Tab.LIBRARY && shelfOpen != null -> goBack()
            tab != Tab.RADIO -> tapTab(Tab.RADIO)
            else -> @Suppress("DEPRECATION") super.onBackPressed()
        }
    }

    // ---------------------------------------------------------------- going places
    fun openChannel(id: String) {
        player.close()
        tab = Tab.CHANNELS
        channelOpen = id
        show()
    }

    fun openShelf(s: Shelf) {
        player.close()
        tab = Tab.LIBRARY
        shelfOpen = s
        show()
    }

    fun makeSongFor(id: String?) {
        player.close()
        tab = Tab.CREATE
        channelOpen = null
        shelfOpen = null
        show()
        createPage()?.songFor(id)
    }

    fun openSettings() = startActivity(Intent(this, SettingsActivity::class.java))

    // ---------------------------------------------------------------- playing
    /** Hide a channel on this phone, or show it again. The computer is not told: nothing changes for anybody else. */
    fun hide(id: String, hidden: Boolean) {
        Prefs.hidden = if (hidden) Prefs.hidden + id else Prefs.hidden - id
        if (hidden && channelOpen == id) channelOpen = null
        show()
        PlaybackService.instance?.channelsChanged()
    }

    /** "Play black channel on 10FWD", said to the phone or the car. Either name will do; with no name, or one nobody
     *  has, the last channel goes on. */
    private fun playByName(said: String) {
        if (stations.isEmpty()) { saidBeforeLoaded = said; return }
        val hit = Names.match(said, stations.shownFirst())
        if (hit == null && said.isNotBlank()) toast("No channel is called \"$said\"", long = true)
        (hit ?: tuned())?.let { play(it) }
    }

    // ---------------------------------------------------------------- the computer
    fun refresh() {
        work({ Api.resolve(true) ?: throw Api.Unreachable(); Api.stations() }, bad = { e ->
            when {
                e is Api.AuthNeeded -> { setChip("SIGN IN", R.color.gold); setNotice("Somebody has to say who is listening.", "SIGN IN") { openSettings() } }
                Prefs.lanUrl.isEmpty() && Prefs.tailUrl.isEmpty() -> {
                    setChip("NOT SET UP", R.color.gold)
                    setNotice("Type in the address of your Ten Forward to begin.", "SET UP") { openSettings() }
                }
                e is Api.Unreachable -> {
                    setChip("OFFLINE", R.color.red)
                    setNotice(if (stations.isEmpty()) "Can't reach Ten Forward. Is the computer on?"
                              else "Can't reach Ten Forward. Songs kept on this phone still play.", "RETRY") { noticeText.text = "Looking for it…"; refresh() }
                    retryLater()
                }
                else -> setNotice(why(e), "RETRY") { noticeText.text = "Asking again…"; refresh() }
            }
        }) { list ->
            setChip(if (Api.via == "wifi") "HOME WI-FI" else "AWAY", if (Api.via == "wifi") R.color.lav else R.color.blue)
            setNotice(null)
            took(list)
            Keep.refill(this, list)
            // it was playing kept songs while the computer was away: line the radio up behind this one now
            if (Radio.status.startsWith("Can't reach")) {
                Radio.status = ""
                Radio.changed()
                PlaybackService.instance?.requeue()
            }
            tuneWhenLoaded?.let { id -> station(id)?.let { tuneWhenLoaded = null; play(it) } }
            saidBeforeLoaded?.let { saidBeforeLoaded = null; playByName(it) }
            if (!askedAboutUpdate) {
                askedAboutUpdate = true
                UpdateFlow.offerIfNewer(this, updates, main)
            }
        }
    }

    private fun took(list: List<Station>) {
        stations = list
        Keep.rememberStations(list)
        current()?.onStations()
        drawHead()
        onRadio()
    }

    /** A channel was changed from this screen: show it at once. The full list follows from the computer. */
    fun changed(id: String, key: String, value: Any) {
        stations = stations.map { if (it.id == id) Station.from(org.json.JSONObject(it.raw.toString()).put(key, value)) else it }
        Keep.rememberStations(stations)
        current()?.onStations()
        refresh()
    }

    /** Ask again in 15 s, while the screen is showing: the computer coming on or walking into wifi just works. */
    private fun retryLater() {
        retryRun?.let { main.removeCallbacks(it) }
        if (!visible) return
        val r = Runnable { if (visible) refresh() }
        retryRun = r
        main.postDelayed(r, 15_000L)
    }

    private fun setChip(text: String, color: Int) {
        chipText = text
        chipColor = color
        drawHead()
    }

    private var noticeNow: Triple<String, String, () -> Unit>? = null

    private fun setNotice(text: String?, button: String = "", act: () -> Unit = {}) {
        noticeNow = text?.let { Triple(it, button, act) }
        drawNotice()
    }

    private fun drawNotice() {
        val n = noticeNow
        notice.visibility = if (n == null) View.GONE else View.VISIBLE
        n ?: return
        noticeText.text = n.first
        noticeButton.text = n.second
        noticeButton.setOnClickListener { n.third() }
    }

    // ---------------------------------------------------------------- coming and going
    override fun onStart() {
        super.onStart()
        Watch.add(this)
        Watch.begin(this)
        onBuilding()
        refresh()
    }

    override fun onStop() {
        retryRun?.let { main.removeCallbacks(it) }
        createPage()?.leave()
        Watch.remove(this)
        Watch.end()
        super.onStop()
    }

    override fun onDestroy() {
        inner?.close()
        pages.values.forEach { it.close() }
        main.removeCallbacksAndMessages(null)
        updates.shutdown()
        super.onDestroy()
    }

    override fun onRadio() {
        super.onRadio()
        current()?.onRadio()
    }

    override fun onBuilding() {
        building.text = Watch.line
        building.visibility = if (Watch.line.isEmpty()) View.GONE else View.VISIBLE
    }

    override fun onChannelReady(id: String, name: String) {
        toast("$name is ready", long = true)
        refresh()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, results)
        if (requestCode == ASK_MIC) createPage()?.hum?.micAnswer(results.isNotEmpty() && results[0] == PackageManager.PERMISSION_GRANTED)
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        @Suppress("DEPRECATION") super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == PICK_FILE && resultCode == RESULT_OK) data?.data?.let { createPage()?.hum?.useFile(it) }
    }
}
