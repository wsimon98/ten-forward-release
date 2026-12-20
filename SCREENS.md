# Screens

A **screen** is a full-screen page for a TV: looping background video, slides that come and go over it, and one
or two 10FWD channels playing. The same page can be copied to a folder that needs no internet, or to a website,
and it can be listened to as a radio station.

Open the **Screens** tab to make one. Everything below is what the tab does, written out.

## Where things are

| Piece | File |
|---|---|
| Server: pages, settings, uploads, the folder and website copies | `screens.py` (hooked into `server.py` by one `try: import screens` block) |
| QR codes (own encoder, no outside service) | `qrgen.py` |
| The page a TV shows | `static/screen/index.html`, `screen.js`, `screen.css`, `effects.js` |
| Looks | `static/screen/themes/clean.css`, `pixel.css` (+ `pixel.ttf`, Pixelify Sans, OFL) |
| Screens tab in the app | `static/screens.js`, `static/screens.css` (the tab adds itself to the page) |
| A radio address on your own web server | `tools/screen_radio.py` |
| The screens themselves | `screens/<name>/screen.json` + `media/` (made the first time you save one) |

Addresses: `/screen/` (list), `/screen/<name>/` (the page, open to anyone who can reach the app, like the dial),
`/api/screens…` (admin only).

## What a screen holds

- **Slides:** words (title + lines, a line in `*stars*` is the highlight), a link shown as a QR code (on a web
  page the code is also a link that can be clicked or tapped), one picture, or a folder of pictures shown one
  after another in name order (a menu, or a PowerPoint exported as pictures). No raw HTML.
- **Scenes:** each scene has its own videos, effects and slides, and optional dates (`12-01` repeats every year
  and may wrap over New Year; `2027-03-14` is a one-off), days of the week and hours. The first scene that fits
  right now wins; a scene with no dates is the fallback. The page picks the scene itself, so an offline copy
  changes with the seasons too.
- **Videos:** your own files, uploaded in the tab. A scene with several plays them in order or at random, each for
  the number of minutes you set. With no video the page shows a slow glow.
- **Effects** (snow, snowball kids, fireflies, falling leaves) show only while a slide is up, so the video plays
  clean in between. A scene can set them to "all the time".
- **Looks:** `clean` and `pixel`. A look is one CSS file.
- **Keys on the page:** 1-9 show a slide, 0 hide it, N next song, F next video, M mute. `?scene=<name>` forces
  a scene, `?preview=1` is silent and never counts as a listener.

## Music

A screen plays the finished songs its channel already has (hearted first, then newest; shuffled, no repeat until
all have played). It is **not** a listener:

- "Songs this screen wants at least" (default 10): if the channel has fewer, one new song at a time is asked for
  until it does. Never when the power switch or Auto stock is off, the channel's own auto-generate is off, or the
  channel is Favorites.
- "New songs for this screen":
  - *No* (default): nothing beyond the minimum above.
  - *Yes, while this screen is open on a TV*: the screen counts as a listener, so the radio keeps its channels
    stocked and each song it plays is marked played.
  - *Every day between two times* (like 22:00-06:00, in the time zone of the browser that saved it) and *For the
    next few hours, then stop* (up to 24, counted from the save): once a minute each of the screen's channels with
    nothing queued is asked for one song, whether or not a TV is on. About 12 songs an hour in all. The power
    switch, Auto stock and the channel's own settings still apply.
- A screen's songs are background songs, like the radio's own restocking. They wait while the graphics card they
  would be made on is busy with other work, and stop while the disk is nearly full (Settings: "Background songs
  wait while the card is making a video", "Stop background songs below (GB free on the disk)"). The screen's box
  in the tab says so when that is why nothing is being made.
- To add songs by hand at any time: Channels tab, Edit the channel, "Make more songs now".
- "Like a radio" (on by default): the page reads the song, and the place in it, off the clock. Every TV and every
  visitor to a website copy hears the same moment, and someone who arrives later joins part-way through. No server
  is involved: the order is a shuffle seeded by the list of songs and by how many times the list has gone round
  since 2026-01-01, so any copy holding the same songs agrees. Copies holding different songs (a website copy
  between two publishes) do not. A song never plays twice running where one round of the list meets the next.
  Skipping (N) is off in this mode. Unticked, each TV shuffles on its own.
- Radio address: `/screen/<name>/radio.mp3` is the screen as a radio station, one steady MP3 stream (192 kbit/s)
  for a radio app, a smart speaker or VLC on the network. It follows the same clock as the page, so it plays the
  same song at the same moment (a radio app holds a few seconds back, so it runs that far behind). It is made
  once per screen while anyone listens, whatever the number of listeners (40 at most): ffmpeg encodes each song in
  a few seconds shortly before it is due, and the frames go out as one unbroken run at the speed they are heard.
  It stops ten seconds after the last listener leaves. It works whether or not "Like a radio" is ticked: the
  stream is always by the clock. It needs `ffmpeg` on the computer that runs 10FWD.
- "Second channel" (optional): the screen takes turns between the two, song by song, each with its own shuffled
  order. Nothing on screen says which channel a song is from. The minimum above is per channel. A published or
  downloaded copy gets its songs half from each.

## Three ways it runs, one page

| Where | How |
|---|---|
| Inside 10FWD | `http://<this computer>:8410/screen/<name>/`. Looks for changes once a minute. |
| A folder with no internet | Screens tab, "Download as a folder" (or `python screens.py export <name> <folder> --songs 30`). Unzip, run `Start screen`. |
| A website | Screens tab, "Put it on a website" (below). Plain files; visitors never reach this computer and cannot cause a song to be made. |

The folder and the website copy are the same thing: page, look, media, N songs in `tracks/`, and the settings
baked into `config.js`.

## Put it on a website

In the Screens tab, each screen has a "Put it on a website" box: server, account, folder on the server, how many
songs to send, and whether to refresh by itself (never / hourly / daily / weekly). Test checks the login and the
folder; Publish now copies the screen there. It works with any site, WordPress or not: the screen is a folder of
plain files beside the rest of the site.

What you need from your web host: either an SSH login, or an FTP account. A typical set of answers for the box:

| Box | Example |
|---|---|
| Server | `example.org` (the name you use for SSH or FTP, not the `https://` address) |
| Account | the login name your host gave you |
| Folder on the server | `/var/www/html/screens` or `public_html/screens`: a **new** folder inside the folder your site is served from |
| Its address on your site | `https://example.org/screens/` |

| Way in | What is kept on this computer | How it copies |
|---|---|---|
| SSH with this computer's key | A key pair 10FWD makes for itself in `data/screens_publish/`. No password. The public half is shown in the box; it goes once into `~/.ssh/authorized_keys` of the account on the web server. | rsync when both ends have it, otherwise a tar stream into a new folder that is then swapped in. |
| FTP with a password | The password, in `screens/<name>/publish.json` (readable by the app's user only; never sent back to the browser). | Encrypted FTP by default; file by file, unchanged big files skipped, files no longer in the screen deleted. |

Rules it keeps:

- The target folder must be new, empty, or an earlier copy of a screen (marked by a `.10fwd-screen` file). A
  folder holding anything else is refused and left alone, so a typo cannot wipe a site.
- The TV start files (`Start screen.bat`, `start-screen.sh`, `README.txt`) are left out of a website copy.
- The first connection to a server remembers its identity (`data/screens_publish/known_hosts`); if that later
  changes, publishing stops with an error.
- The last result (when, how many songs, or the error in plain words) is shown in the box and kept in
  `screens/<name>/publish_state.json`.
- Songs you publish are on the open web for anyone with the address. Publish only what you are happy to share.

**Link preview:** the box also takes a title, a line of words and one of the screen's pictures (about 1200 by 630).
They are written into the website copy's page as the tags Facebook, text messages and the like read when the
address is shared. The picture needs "Its address on your site" filled in. A link that was shared before the
preview existed may keep showing nothing until the service reads the page again (Facebook: Sharing Debugger,
"Scrape Again").

Behind a caching service: the page asks for `config.js` afresh on every load and puts the settings' version in the
address of everything else (styles, code, videos, pictures), so a republish shows up at once instead of when the
cache expires.

`python screens.py publish <name>` does exactly what Publish now does, from a command line (for a scheduled job).

### A radio address on the website

A website copy is plain files, and a radio app needs something that keeps sending sound. Two ways, and the first is
the one to use when the web server is yours:

**1. The web server makes the stream itself** (`tools/screen_radio.py`). One file, needing only Python 3 and ffmpeg
on the web server. It reads the published folder (`config.js` and `tracks/`) and follows the same clock as the page,
so it needs nothing from 10FWD: the stream keeps playing when the computer that runs 10FWD is off, and a standby web
server that holds a copy of the folder can run its own and lands on the same song.

    python3 screen_radio.py /var/www/site/screens     # 127.0.0.1:8491, address /radio.mp3, 128 kbit/s, 20 listeners
    python3 screen_radio.py FOLDER --now              # prints the song the clock has on, and stops

Run it as a service, then pass one address of the site on to it:

    Apache   ProxyPassMatch "^/screens/(radio\.mp3)$" "http://127.0.0.1:8491/$1" flushpackets=on
             <Location "/screens/radio.mp3">
               Header always set Cache-Control "no-store"
             </Location>
    nginx    location = /screens/radio.mp3 { proxy_pass http://127.0.0.1:8491/radio.mp3; proxy_buffering off;
                                             proxy_read_timeout 1h; add_header Cache-Control "no-store" always; }
    Caddy    handle /screens/radio.mp3 { rewrite * /radio.mp3
                                         reverse_proxy 127.0.0.1:8491 { flush_interval -1 } }

(Apache: write the rule with the bracket and `$1` as shown. Without them it adds the visitor's address to the end
and the stream answers "not found".)

Copy `screen_radio.py` to the web server again after updating 10FWD: the page and the stream must work out the
song order the same way.

**2. The web server forwards to 10FWD.** `/screen/<name>/web-radio.mp3` in 10FWD plays the songs of the last
publish (kept in `published.json`), 128 kbit/s, 20 listeners at most. Same rules as above with
`http://10FWD-ADDRESS:8410/screen/NAME/web-radio.mp3` as the target. Nothing to install on the web server, but the
stream stops whenever 10FWD is off or out of reach.

Hosting that only takes files (FTP) can do neither; the page there still plays like a radio.

## Shared videos

Besides a screen's own uploads, every screen can pick from two folders of shared videos (shown as "built in" in the
Screens tab):

- `static/screen/pack/`: videos that ship with the app. **There are none yet**, so the list starts empty.
- `screens/_pack/`: this install's own clips for all its screens. Put `.mp4` files there.

Stock-video sites generally let you show their clips on your own TV or website but not pass them on inside another
product. Read the licence of anything you use.

## Not tried yet

Refresh-by-itself over many days; FTP against a commercial hosting company; a downloaded folder opened straight
from a `file://` path on a TV; any of Screens on Windows; a smart speaker on the radio address.
