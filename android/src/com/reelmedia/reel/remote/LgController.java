package com.reelmedia.reel.remote;

import java.io.IOException;
import java.net.ConnectException;
import java.net.InetSocketAddress;
import java.net.NoRouteToHostException;
import java.net.SocketTimeoutException;
import java.net.URI;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * LG webOS: SSAP over a TLS WebSocket on 3001 (3000 without TLS on older firmware). The first
 * time, the TV asks the user to approve the remote and issues a device-specific key.
 * Buttons travel on the
 * separate pointer-input socket the TV hands out, as the TV's own phone app does.
 */
final class LgController implements Controller {
    static final int CONNECT_TIMEOUT = 3000, REPLY_SECONDS = 10, ALLOW_SECONDS = 120;
    /** A TV that is on answers its power state at once; silence this long means it is going or gone. */
    static final int POWER_STATE_SECONDS = 3;
    static final String NOT_ANSWERING = "The LG TV is not answering. It may be off: the power button tries to wake it.";
    static final String NO_WAKE = "The LG TV is off, and this phone does not know how to wake it yet. Turn the TV on with its "
            + "own remote once while this remote is open; after that the phone can turn it on.";
    static final String DID_NOT_WAKE = "Sent wake-ups, but the LG TV did not come on. On the TV, check that Turn on via Wi-Fi is on "
            + "(Settings > General > Devices > External Devices > TV On With Mobile).";
    /** A press this soon after this phone turned the TV off means "on", whatever the TV says while it shuts down. */
    static final long JUST_OFF_MILLIS = 20000;
    // Permissions used by the user-approved remote control session.
    static final List<String> PERMISSIONS = Arrays.asList("LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CLOSE", "TEST_OPEN",
            "TEST_PROTECTED", "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK", "CONTROL_INPUT_MEDIA_RECORDING",
            "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_TV", "CONTROL_POWER", "CONTROL_TV_SCREEN", "READ_APP_STATUS",
            "READ_CURRENT_CHANNEL", "READ_INPUT_DEVICE_LIST", "READ_NETWORK_STATE", "READ_RUNNING_APPS", "READ_TV_CHANNEL_LIST",
            "WRITE_NOTIFICATION_TOAST", "READ_POWER_STATE", "READ_COUNTRY_INFO", "CONTROL_INPUT_TEXT", "CONTROL_MOUSE_AND_KEYBOARD",
            "READ_INSTALLED_APPS", "READ_SETTINGS");
    private static final Map<String, Object> CLOSED = Json.map("type", "closed");

    private final Tv tv;
    private final RemoteNet net;
    private final Events events;
    private final LinkedBlockingQueue<Map<String, Object>> replies = new LinkedBlockingQueue<Map<String, Object>>();
    private volatile WebSocket main, input;
    /** Wakes a wait on the TV; set by every close. */
    private volatile boolean aborted;
    /** Counts stops asked for from outside (disconnect()), which long work such as waking must honour. */
    private final AtomicInteger stops = new AtomicInteger();
    private volatile long turnedOffAt;
    private boolean triedDescription;
    private int counter;
    /** Test hooks: where the hardware-address search goes, and how long waking keeps trying. */
    volatile InetSocketAddress searchTarget = Discovery.SSDP;
    volatile int wakeMillis = 30000;

    LgController(Tv tv, RemoteNet net, Events events) {
        this.tv = tv;
        this.net = net;
        this.events = events;
    }

    static Map<String, Object> manifest() {
        return Json.map("manifestVersion", 1L, "appVersion", "1.1", "permissions", PERMISSIONS);
    }

    @Override public boolean connected() {
        WebSocket m = main, i = input;
        return m != null && m.isOpen() && i != null && i.isOpen();
    }

    @Override public boolean supports(Key key) { return key == Key.POWER || key.lg != null; }

    @Override public String connect() throws TvException {
        if (connected()) return null;
        int run = stops.get();
        closeSockets();
        aborted = false;
        replies.clear();
        WebSocket socket = null;
        IOException failure = null;
        int[][] ports = {{tv.lgSecurePort(), 1}, {tv.lgPlainPort(), 0}};
        for (int[] port : ports) {
            try {
                socket = WebSocket.open(net, tv.address, port[0], port[1] == 1, "/", CONNECT_TIMEOUT, 1 << 20);
                break;
            } catch (ConnectException refused) {
                failure = refused;  // Answering, but not on this port.
            } catch (SocketTimeoutException | NoRouteToHostException silent) {
                failure = silent;  // Off or away: do not wait again on the other port.
                break;
            } catch (IOException other) {
                failure = other;
            }
        }
        if (socket == null) throw new TvException(TvException.Kind.UNREACHABLE, NOT_ANSWERING, failure);
        main = socket;
        socket.start(new WebSocket.Listener() {
            @Override public void message(String text) {
                try { replies.offer(Json.object(Json.parse(text))); } catch (IllegalArgumentException ignored) { /* Not JSON. */ }
            }

            @Override public void closed(IOException why) { replies.offer(CLOSED); }
        }, "reel-lg-main");
        try {
            send(Json.map("id", "hello", "type", "hello", "payload", Json.map()));
            await("hello", "hello", 3, true);  // Some firmware does not answer.
            // Newer firmware expects this before registration; an unregistered refusal is expected.
            send(Json.map("id", "info", "type", "request", "uri", "ssap://system/getSystemInfo", "payload", Json.map()));
            await("info", null, 5, true);
            register();
            openInput();
            learnMacs();
            return null;
        } catch (TvException error) {
            closeSockets();
            throw error;
        } catch (IOException error) {
            closeSockets();
            // A stop asked for from outside; otherwise the TV answered, then went quiet (shutting down or starting up).
            if (stops.get() != run) throw new TvException(TvException.Kind.FAILED, "Stopped.", error);
            throw new TvException(TvException.Kind.UNREACHABLE, "The LG TV stopped responding. Try again.", error);
        }
    }

    private void send(Map<String, Object> message) throws IOException {
        WebSocket socket = main;
        if (socket == null) throw new IOException("Not connected.");
        socket.send(Json.write(message));
    }

    /** The next message with this id (or of this type); null on timeout when quiet is set. */
    private Map<String, Object> await(String id, String type, int seconds, boolean quiet) throws IOException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(seconds);
        while (true) {
            long left = deadline - System.nanoTime();
            Map<String, Object> message;
            try {
                message = left <= 0 ? null : replies.poll(left, TimeUnit.NANOSECONDS);
            } catch (InterruptedException stop) {
                Thread.currentThread().interrupt();
                throw new IOException("Interrupted.");
            }
            if (message == null) {
                if (quiet) return null;
                throw new SocketTimeoutException("The LG TV did not answer.");
            }
            if (message == CLOSED) {
                replies.offer(CLOSED);  // Later waits see it too.
                throw new IOException("The LG TV closed the connection.");
            }
            Object messageId = message.get("id");
            if (id != null && messageId != null && id.equals(String.valueOf(messageId))) return message;
            if (type != null && type.equals(message.get("type"))) return message;
        }
    }

    private void register() throws IOException {
        String id = "register_" + (++counter);
        Map<String, Object> payload = Json.map("forcePairing", false, "pairingType", "PROMPT", "manifest", manifest());
        if (tv.key != null) payload.put("client-key", tv.key);
        send(Json.map("type", "register", "id", id, "payload", payload));
        Map<String, Object> reply = await(id, null, REPLY_SECONDS, false);
        if ("response".equals(reply.get("type")) && "PROMPT".equals(Json.object(reply.get("payload")).get("pairingType"))) {
            events.waitingForAllow(tv);
            reply = await(id, null, ALLOW_SECONDS, true);
            if (reply == null) throw new TvException(TvException.Kind.NOT_ALLOWED, "The LG TV did not get an answer in time. Press any "
                    + "button to ask again, then choose Allow on the TV with its own remote.");
        }
        if (!"registered".equals(reply.get("type"))) {
            String error = Json.string(reply, "error");
            throw new TvException(TvException.Kind.NOT_ALLOWED, "The LG TV did not allow this phone" + (error == null ? "" : " (" + error + ")")
                    + ". Press any button to ask again, then choose Allow on the TV. If the TV does not ask, turn on LG Connect "
                    + "Apps in its network settings.");
        }
        String key = Json.string(Json.object(reply.get("payload")), "client-key");
        if (key != null && !key.isEmpty() && key.length() <= 256 && !key.equals(tv.key)) {
            tv.key = key;
            events.tvChanged(tv);
        }
    }

    /** A request on the main socket; the reply payload, or a TvException with the TV's error. */
    private Map<String, Object> request(String uri, Map<String, Object> payload) throws IOException {
        return request(uri, payload, REPLY_SECONDS);
    }

    private Map<String, Object> request(String uri, Map<String, Object> payload, int seconds) throws IOException {
        String id = "reel_" + (++counter);
        send(Json.map("id", id, "type", "request", "uri", "ssap://" + uri, "payload", payload));
        Map<String, Object> reply = await(id, null, seconds, false);
        Map<String, Object> result = Json.object(reply.get("payload"));
        if ("error".equals(reply.get("type")) || Boolean.FALSE.equals(result.get("returnValue"))) {
            String error = Json.string(reply, "error");
            if (error == null) error = Json.string(result, "errorText");
            throw new TvException(TvException.Kind.FAILED, "The LG TV refused that" + (error == null ? "." : ": " + error + "."));
        }
        return result;
    }

    /** Accept the input socket only on this TV's own address and control ports. */
    static boolean inputPathAllowed(String path, Tv tv) {
        try {
            URI uri = new URI(path);
            String scheme = uri.getScheme();
            if (!"ws".equals(scheme) && !"wss".equals(scheme)) return false;
            if (!tv.address.equals(uri.getHost())) return false;
            int port = uri.getPort();
            if ("wss".equals(scheme) ? port != tv.lgSecurePort() : port != tv.lgPlainPort()) return false;
            return uri.getRawPath() != null && uri.getRawPath().startsWith("/") && uri.getRawPath().length() <= 512;
        } catch (Exception bad) {
            return false;
        }
    }

    private void openInput() throws IOException {
        String path = Json.string(request("com.webos.service.networkinput/getPointerInputSocket", Json.map()), "socketPath");
        if (path == null || !inputPathAllowed(path, tv))
            throw new TvException(TvException.Kind.FAILED, "The LG TV offered an unexpected button connection.");
        URI uri = URI.create(path);
        String rest = uri.getRawPath() + (uri.getRawQuery() == null ? "" : "?" + uri.getRawQuery());
        WebSocket socket = WebSocket.open(net, tv.address, uri.getPort(), "wss".equals(uri.getScheme()), rest, CONNECT_TIMEOUT, 65536);
        socket.start(new WebSocket.Listener() {
            @Override public void message(String text) {}  // The TV's cursor events are not needed.

            @Override public void closed(IOException why) {}
        }, "reel-lg-input");
        input = socket;
    }

    /** The hardware addresses that wake the TV later: from the TV itself, else from its network description. */
    private void learnMacs() {
        boolean changed = false;
        try {
            for (String mac : macsIn(request("com.webos.service.connectionmanager/getinfo", Json.map()), 0)) changed |= tv.addMac(mac);
        } catch (IOException refused) {
            // Some firmware, or the permissions granted, refuse this; the TV's UPnP description says it too.
        }
        if (tv.macs().isEmpty() && !triedDescription) {
            triedDescription = true;
            changed |= Discovery.learnLgMacs(net, tv, searchTarget, 1500);
        }
        if (changed) events.tvChanged(tv);
    }

    /**
     * Hardware addresses anywhere in getinfo's answer (wiredInfo / wifiInfo.macAddress on the TVs seen
     * so far). Bluetooth and Wi-Fi Direct addresses cannot wake a TV.
     */
    static List<String> macsIn(Map<String, Object> value, int depth) {
        List<String> out = new ArrayList<String>();
        if (depth > 4) return out;
        for (Map.Entry<String, Object> entry : value.entrySet()) {
            String name = entry.getKey().toLowerCase(Locale.ROOT);
            if (name.contains("bluetooth") || name.contains("p2p") || name.startsWith("bt")) continue;
            if (entry.getValue() instanceof String) {
                if (name.contains("mac")) out.add((String) entry.getValue());
            } else if (entry.getValue() instanceof Map) {
                out.addAll(macsIn(Json.object(entry.getValue()), depth + 1));
            }
        }
        return out;
    }

    private void button(String name) throws TvException {
        connect();
        try {
            input.send("type:button\nname:" + name + "\n\n");
        } catch (IOException | NullPointerException error) {
            closeSockets();
            throw new TvException(TvException.Kind.UNREACHABLE, "The LG TV stopped responding. Press the button again.");
        }
    }

    private Map<String, Object> call(String uri, Map<String, Object> payload) throws TvException {
        connect();
        try {
            return request(uri, payload);
        } catch (TvException refused) {
            throw refused;
        } catch (IOException error) {
            closeSockets();
            throw new TvException(TvException.Kind.UNREACHABLE, "The LG TV stopped responding. Try again.", error);
        }
    }

    @Override public void press(Key key) throws TvException {
        if (key == Key.POWER) { power(); return; }
        if (key.lg == null) throw new TvException(TvException.Kind.FAILED, "An LG TV has no such button.");
        button(key.lg);
    }

    @Override public void text(String text) throws TvException {
        if (!text.isEmpty()) call("com.webos.service.ime/insertText", Json.map("text", text, "replace", 0L));
    }

    /** The apps on the TV's home-screen launcher, id to title, from listLaunchPoints' answer. */
    static Map<String, String> launchPointsIn(Map<String, Object> result) {
        Map<String, String> out = new java.util.LinkedHashMap<String, String>();
        for (Object each : Json.array(result.get("launchPoints"))) {
            Map<String, Object> point = Json.object(each);
            String id = Json.string(point, "id"), title = Json.string(point, "title");
            if (id != null && !out.containsKey(id)) out.put(id, title == null ? "" : title);
        }
        return out;
    }

    /**
     * Opens the app by its id on this TV: looked up in the TV's own list of apps (by id, else by name),
     * since only some of the LG ids are published. If the TV will not list its apps, the known id is tried.
     */
    @Override public String launch(App app) throws TvException {
        Map<String, String> installed;
        try {
            installed = launchPointsIn(call("com.webos.applicationManager/listLaunchPoints", Json.map()));
        } catch (TvException refused) {
            if (refused.kind != TvException.Kind.FAILED) throw refused;
            installed = null;
        }
        String id = installed == null ? null : app.pick(installed, app.lg);
        boolean listed = id != null;
        if (id == null) id = app.lg;  // Not listed (or no list): the TV can still have it under its known id.
        if (id == null || !App.safeId(id)) {
            if (installed == null) throw new TvException(TvException.Kind.FAILED, "The LG TV would not list its apps, so " + app.label
                    + " could not be found on it.");
            throw new TvException(TvException.Kind.FAILED, app.missingOn(tv));
        }
        try {
            call("system.launcher/launch", Json.map("id", id));
        } catch (TvException refused) {
            if (refused.kind != TvException.Kind.FAILED || listed) throw refused;
            throw new TvException(TvException.Kind.FAILED, app.missingOn(tv), refused);
        }
        return "Opening " + app.label + " on " + tv.name + ".";
    }

    @Override public void backspace() throws TvException { call("com.webos.service.ime/deleteCharacters", Json.map("count", 1L)); }

    @Override public void enter() throws TvException { call("com.webos.service.ime/sendEnterKey", Json.map()); }

    /** What getPowerState says; null state on firmware without it, which only answers when on. */
    static final class Power {
        final String state, processing;

        Power(String state, String processing) {
            this.state = state;
            this.processing = processing;
        }

        /** On, screen off included; "Active Standby", "Suspend", "Power Off" or a shutdown under way are off. */
        boolean on() {
            if (processing != null) {
                String p = processing.toLowerCase(Locale.ROOT);
                if (p.contains("off") || p.contains("suspend") || p.contains("standby")) return false;
            }
            return state == null || "Active".equals(state) || "Screen Saver".equals(state) || "Screen Off".equals(state);
        }
    }

    /** The TV's power state; an IOException if it stopped answering (it is going off, or already gone). */
    private Power powerState() throws IOException {
        try {
            Map<String, Object> result = request("com.webos.service.tvpower/power/getPowerState", Json.map(), POWER_STATE_SECONDS);
            return new Power(Json.string(result, "state"), Json.string(result, "processing"));
        } catch (TvException refused) {
            if (refused.kind != TvException.Kind.FAILED) throw refused;
            return new Power(null, null);  // Older firmware has no such request: it answered, so it is on.
        }
    }

    private boolean justTurnedOff() {
        return turnedOffAt != 0 && System.currentTimeMillis() - turnedOffAt < JUST_OFF_MILLIS;
    }

    @Override public String power() throws TvException {
        int run = stops.get();
        Power power;
        try {
            connect();
            power = powerState();
        } catch (TvException off) {
            if (off.kind != TvException.Kind.UNREACHABLE) throw off;
            return wake(run);
        } catch (IOException gone) {
            // The connection outlived the TV (turned off with its own remote, say): wake it.
            closeSockets();
            if (stops.get() != run) throw new TvException(TvException.Kind.FAILED, "Stopped.", gone);
            return wake(run);
        }
        if (power.on() && !justTurnedOff()) {
            try {
                if ("Screen Off".equals(power.state)) {
                    request("com.webos.service.tvpower/power/turnOnScreen", Json.map());
                    return "Turning the LG TV's screen on.";
                }
                request("system/turnOff", Json.map());
                turnedOffAt = System.currentTimeMillis();
                closeSockets();
                return "Turning the LG TV off.";
            } catch (TvException refused) {
                throw refused;
            } catch (IOException error) {
                closeSockets();
                throw new TvException(TvException.Kind.UNREACHABLE, "The LG TV stopped responding. Try again.", error);
            }
        }
        closeSockets();
        return wake(run);
    }

    /**
     * Wake-on-LAN, again and again, until the TV says it is on. A TV still shutting down ignores the
     * first wake-ups, and one packet can be lost on Wi-Fi, so a single try is not enough.
     */
    private String wake(int run) throws TvException {
        if (tv.macs().isEmpty()) throw new TvException(TvException.Kind.UNREACHABLE, NO_WAKE);
        if (events != null) events.working(tv, "Turning the LG TV on…");
        // Just turned off by this phone: it may still say "Active" for a moment, so see it go down first.
        boolean seenOff = !justTurnedOff();
        long deadline = System.currentTimeMillis() + wakeMillis;
        while (true) {
            if (stops.get() != run) throw new TvException(TvException.Kind.FAILED, "Stopped.");
            WakeOnLan.send(net, tv.macs(), tv.address);
            try {
                connect();
                Power power = powerState();
                if (power.on() && seenOff) {
                    turnedOffAt = 0;
                    if ("Screen Off".equals(power.state)) {
                        try { request("com.webos.service.tvpower/power/turnOnScreen", Json.map()); } catch (IOException ignored) { /* It is on. */ }
                    }
                    return "The LG TV is on.";
                }
                if (!power.on()) seenOff = true;
                closeSockets();
            } catch (TvException away) {
                if (away.kind != TvException.Kind.UNREACHABLE) throw away;
                seenOff = true;
            } catch (IOException away) {
                closeSockets();  // Answered, then went quiet: on its way down.
                seenOff = true;
            }
            if (System.currentTimeMillis() > deadline) break;
            try {
                Thread.sleep(1000);
            } catch (InterruptedException stop) {
                Thread.currentThread().interrupt();
                throw new TvException(TvException.Kind.FAILED, "Stopped.");
            }
        }
        throw new TvException(TvException.Kind.UNREACHABLE, DID_NOT_WAKE);
    }

    @Override public void keepAlive() {
        WebSocket m = main, i = input;
        try {
            if (m != null && m.isOpen()) m.ping();
            if (i != null && i.isOpen()) i.ping();
        } catch (IOException gone) {
            closeSockets();
        }
    }

    @Override public void disconnect() {
        stops.incrementAndGet();
        closeSockets();
    }

    private void closeSockets() {
        aborted = true;
        WebSocket m = main, i = input;
        main = null;
        input = null;
        if (i != null) i.close();
        if (m != null) m.close();
        replies.offer(CLOSED);
    }
}
