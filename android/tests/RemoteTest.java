package com.reelmedia.reel.remote;

import java.io.ByteArrayOutputStream;
import java.io.FilterInputStream;
import java.io.FilterOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

/**
 * The phone remote's protocol core, run on the desktop JVM.
 *   java RemoteTest                      offline checks (run by build.py on every build)
 *   java RemoteTest standins CONTROL ROKU LG_SECURE LG_PLAIN SSDP
 *                                        end to end against tests/phone_remote_standins.py
 */
public final class RemoteTest {
    private static int checks;

    private static void check(boolean ok, String name) {
        if (!ok) throw new AssertionError("FAIL " + name);
        checks++;
        System.out.println("PASS " + name);
    }

    public static void main(String[] args) throws Exception {
        offline();
        if (args.length > 0 && args[0].equals("standins")) standins(Integer.parseInt(args[1]), Integer.parseInt(args[2]),
                Integer.parseInt(args[3]), Integer.parseInt(args[4]), Integer.parseInt(args[5]));
        System.out.println(checks + " remote checks passed");
    }

    // ------------------------------------------------------------------ offline

    static void offline() {
        Map<String, Object> parsed = Json.object(Json.parse("{\"a\":[1,2.5,\"x\\u00e9\\n\",true,null,{\"b\":-3}],\"k\":\"\\\"q\\\"\"}"));
        check(Json.array(parsed.get("a")).size() == 6 && "x\u00e9\n".equals(Json.array(parsed.get("a")).get(2))
                && "\"q\"".equals(parsed.get("k")) && Long.valueOf(-3).equals(Json.object(Json.array(parsed.get("a")).get(5)).get("b")),
                "JSON: nested values, escapes and numbers parse");
        String round = Json.write(Json.map("t", "\u041b\u0413 \"a\"\\\n\u0001", "n", 1L, "l", Arrays.asList("x", 2L), "f", false));
        check(round.equals(Json.write(Json.parse(round))) && round.contains("\\u0001"), "JSON: written text parses back to the same");
        int rejected = 0;
        for (String bad : new String[]{"", "{", "{\"a\":}", "[1,]", "tru", "\"\\x\"", "{} x", "\"\u0001\""}) {
            try { Json.parse(bad); } catch (IllegalArgumentException expected) { rejected++; }
        }
        StringBuilder deep = new StringBuilder();
        for (int i = 0; i < 100; i++) deep.append('[');
        try { Json.parse(deep.toString()); } catch (IllegalArgumentException expected) { rejected++; }
        check(rejected == 9, "JSON: malformed and deeply nested input refused");

        check("10.23.45.12".equals(Lan.address("10.23.45.12")) && "192.168.123.3".equals(Lan.address(" 192.168.123.3 "))
                && "172.24.23.9".equals(Lan.address("172.24.23.9")), "Addresses: home-network addresses accepted");
        int refused = 0;
        for (String bad : new String[]{"203.0.113.19", "100.64.23.17", "127.0.0.1", "10.23.45.255", "10.23.45.0", "192.168.00.5",
                "192.168.0", "10.23.45.1.2", "172.32.0.13", "example.invalid", "192.168.0.300", "", null}) {
            if (Lan.address(bad) == null) refused++;
        }
        check(refused == 13, "Addresses: internet, mesh VPN, loopback, broadcast and malformed addresses refused");
        check("10.23.45.255".equals(Lan.broadcastBeside("10.23.45.11")), "Addresses: wake-up broadcast beside a TV");

        check(RokuController.literal('r').equals("Lit_r") && RokuController.literal(' ').equals("Lit_%20")
                && RokuController.literal('/').equals("Lit_%2F") && RokuController.literal(0x20AC).equals("Lit_%E2%82%AC")
                && RokuController.literal(0x1F600).equals("Lit_%F0%9F%98%80"), "Roku: typed characters encoded as Lit_ keys");
        Map<String, String> info = RokuController.parseDeviceInfo("<device-info>\n\t<model-name>TestModelA</model-name>\n"
                + "\t<friendly-device-name>Sample &amp; TV</friendly-device-name>\n\t<ecp-setting-mode>limited</ecp-setting-mode>\n"
                + "\t<keyed-developer-id />\n</device-info>");
        check("Sample & TV".equals(info.get("friendly-device-name")) && "limited".equals(info.get("ecp-setting-mode"))
                && RokuController.limited(info.get("ecp-setting-mode")) && !RokuController.limited("default"),
                "Roku: device-info read, Limited mode recognised");
        Map<String, String> rokuApps = RokuController.parseApps("<apps>\n\t<app id=\"tvinput.hdmi1\" type=\"tvin\" version=\"1.0.0\">Netflix</app>\n"
                + "\t<app id=\"12\" type=\"appl\" version=\"1.0.0\">Netflix</app>\n\t<app id=\"593099\" type=\"appl\" version=\"2.0.0\">Peacock TV</app>\n"
                + "\t<app id=\"606242\" type=\"appl\" version=\"3.0.0\">Kids &amp; Family on The Roku Channel</app>\n</apps>");
        check(rokuApps.keySet().equals(new java.util.HashSet<String>(Arrays.asList("12", "593099", "606242")))
                && "Kids & Family on The Roku Channel".equals(rokuApps.get("606242")), "Roku: installed apps read; inputs such as HDMI left out");
        Map<String, String> installed = new java.util.LinkedHashMap<String, String>();
        installed.put("1", "YouTube Kids");
        installed.put("2", "Kids & Family on The Roku Channel");
        installed.put("999", "Disney Plus");
        installed.put("p", "Paramount+");
        installed.put("pk", "Peacock TV");
        installed.put("12", "Renamed");
        check("999".equals(App.DISNEY_PLUS.pick(installed, App.DISNEY_PLUS.roku)) && "p".equals(App.PARAMOUNT_PLUS.pick(installed, null))
                && "pk".equals(App.PEACOCK.pick(installed, null)) && "12".equals(App.NETFLIX.pick(installed, "12"))
                && App.YOUTUBE.pick(installed, App.YOUTUBE.roku) == null && App.ROKU_CHANNEL.pick(installed, App.ROKU_CHANNEL.roku) == null,
                "Apps: found by id, else by exact name (Disney Plus is Disney+; YouTube Kids is not YouTube)");
        Tv aRoku = new Tv(Tv.ROKU, null, null, "10.23.45.11"), anLg = new Tv(Tv.LG, null, null, "10.23.45.13");
        boolean offered = !App.ROKU_CHANNEL.offeredOn(anLg) && !App.NETFLIX.offeredOn(null);
        for (App app : App.values()) offered &= app.offeredOn(aRoku) && (app == App.ROKU_CHANNEL || app.offeredOn(anLg));
        check(offered, "Apps: Reel offered on both TVs, The Roku Channel on the Roku only");
        check(App.safeId("12") && App.safeId("com.disney.disneyplus-prod") && App.safeId("youtube.leanback.v4") && !App.safeId("12/../x")
                && !App.safeId("a b") && !App.safeId("x?y") && !App.safeId("") && !App.safeId(null), "Apps: only plain ids go into a request");
        check(LgController.launchPointsIn(Json.object(Json.parse("{\"launchPoints\":[{\"id\":\"netflix\",\"title\":\"Netflix\"},{\"id\":\"x\"},"
                + "{\"title\":\"no id\"},\"junk\",{\"id\":\"netflix\",\"title\":\"Again\"}]}"))).toString().equals("{netflix=Netflix, x=}")
                && LgController.launchPointsIn(Json.map()).isEmpty(), "LG: launcher list read; entries without an id skipped");
        for (Key key : Key.values()) check(key.roku != null || key.lg != null || key == Key.POWER, "Keys: " + key + " maps to a TV");
        check(Key.PLAY_PAUSE.lg == null && Key.PLAY.roku == null && Key.PAUSE.roku == null, "Keys: Roku play/pause toggle, LG separate keys");

        byte[] packet = WakeOnLan.packet("02:00:00:00:00:11");
        boolean shaped = packet.length == 102;
        for (int i = 0; i < 6; i++) shaped &= packet[i] == (byte) 0xFF;
        for (int i = 6; i < 102; i += 6) shaped &= packet[i] == 0x02 && packet[i + 5] == (byte) 0x11;
        check(shaped, "Wake-on-LAN: six 0xFF then the address sixteen times");

        Discovery.Answer roku = Discovery.parse("HTTP/1.1 200 OK\r\nCache-Control: max-age=3600\r\nST: roku:ecp\r\n"
                + "USN: uuid:roku:ecp:STANDIN02\r\nExt: \r\nServer: Roku/1.0.0 UPnP/1.0\r\nLOCATION: http://10.23.45.11:8060/\r\n\r\n", "10.23.45.11");
        Discovery.Answer lg = Discovery.parse("HTTP/1.1 200 OK\r\nLOCATION: http://10.23.45.12:1754/\r\nSERVER: WebOS/1.0.0 UPnP/1.0\r\n"
                + "ST: urn:lge-com:service:webos-second-screen:1\r\nUSN: uuid:0a1b-2c3d::urn:lge-com:service:webos-second-screen:1\r\n\r\n", "10.23.45.12");
        check(roku != null && Tv.ROKU.equals(roku.kind) && "roku:STANDIN02".equals(roku.id) && lg != null && Tv.LG.equals(lg.kind)
                && "lg:0a1b-2c3d".equals(lg.id) && "http://10.23.45.12:1754/".equals(lg.location), "Discovery: Roku and LG answers read");
        check(Discovery.parse(new String(Discovery.search("roku:ecp"), StandardCharsets.US_ASCII).replace("M-SEARCH * HTTP/1.1", "HTTP/1.1 200 OK"), "10.23.45.11") != null
                && Discovery.parse("HTTP/1.1 200 OK\r\nST: roku:ecp\r\nUSN: uuid:roku:ecp:X\r\n\r\n", "203.0.113.5") == null
                && Discovery.parse("HTTP/1.1 200 OK\r\nST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n", "10.23.45.9") == null,
                "Discovery: answers from outside the home network and other devices ignored");

        Tv saved = new Tv(Tv.LG, "lg:abc", "Display A", "10.23.45.12");
        saved.key = "k-123";
        saved.addMac("02-00-00-00-00-12");
        saved.addMac("not a mac");
        String stored = Tv.listToJson(Arrays.asList(saved, new Tv(Tv.ROKU, null, null, "10.23.45.11")));
        String withJunk = stored.substring(0, stored.length() - 1) + ",{\"kind\":\"lg\",\"address\":\"203.0.113.19\"},42]";
        List<Tv> back = Tv.listFromJson(withJunk);
        check(back.size() == 2 && "k-123".equals(back.get(0).key) && back.get(0).macs().equals(Arrays.asList("02:00:00:00:00:12"))
                && "roku:10.23.45.11".equals(back.get(1).id) && "Roku TV".equals(back.get(1).name) && Tv.listFromJson("{oops").isEmpty(),
                "Saved TVs: kept with key and wake address; unreadable entries skipped");

        Tv lgTv = new Tv(Tv.LG, null, null, "10.23.45.12");
        check(LgController.inputPathAllowed("wss://10.23.45.12:3001/resources/abc/netinput.pointer.sock", lgTv)
                && LgController.inputPathAllowed("ws://10.23.45.12:3000/resources/abc/netinput.pointer.sock", lgTv)
                && !LgController.inputPathAllowed("wss://10.23.45.99:3001/resources/abc/netinput.pointer.sock", lgTv)
                && !LgController.inputPathAllowed("wss://10.23.45.12:443/x", lgTv)
                && !LgController.inputPathAllowed("http://10.23.45.12:3001/x", lgTv)
                && !LgController.inputPathAllowed("ws://10.23.45.12:3001/x", lgTv), "LG: button socket only on the TV's own address and ports");
        Map<String, Object> unsigned = LgController.manifest();
        check(!unsigned.containsKey("signed") && !unsigned.containsKey("signatures")
                && Json.array(Json.object(Json.parse(Json.write(unsigned))).get("permissions"))
                .containsAll(Arrays.asList("CONTROL_MOUSE_AND_KEYBOARD", "CONTROL_AUDIO", "CONTROL_POWER", "READ_NETWORK_STATE")),
                "LG: prompt manifest requests the remote permissions without a vendor signature");

        check(new LgController.Power("Active", null).on() && new LgController.Power("Screen Off", null).on()
                && new LgController.Power(null, null).on() && !new LgController.Power("Active Standby", null).on()
                && !new LgController.Power("Active", "Request Power Off").on() && !new LgController.Power("Suspend", null).on()
                && !new LgController.Power("Active", "Prepare Suspend").on(), "LG: power states read: on, screen off, standby, shutting down");
        Map<String, Object> getinfo = Json.object(Json.parse("{\"returnValue\":true,\"wifiInfo\":{\"macAddress\":\"02:00:00:00:01:01\"},"
                + "\"wiredInfo\":{\"macAddress\":\"02:00:00:00:01:02\"},\"bluetoothInfo\":{\"macAddress\":\"02:00:00:00:01:03\"},"
                + "\"p2pInfo\":{\"macAddress\":\"02:00:00:00:01:04\"}}"));
        check(new java.util.HashSet<String>(LgController.macsIn(getinfo, 0)).equals(new java.util.HashSet<String>(
                Arrays.asList("02:00:00:00:01:01", "02:00:00:00:01:02"))), "LG: Wi-Fi and wired addresses taken; Bluetooth and Wi-Fi Direct left");
        check(Discovery.macsInDescription("<root><device><deviceType>urn:lge:device:tv:1</deviceType><lge:wifiMac>02:00:00:00:01:01"
                + "</lge:wifiMac>\n<wiredMac> 02-00-00-00-01-02 </wiredMac><lge:bluetoothMac>02:00:00:00:01:03</lge:bluetoothMac>"
                + "<wifiMac>not one</wifiMac></device></root>").equals(Arrays.asList("02:00:00:00:01:01", "02-00-00-00-01-02"))
                && Discovery.macsInDescription(null).isEmpty(), "LG: Wi-Fi and wired addresses read from its device description");
        Discovery.Answer description = Discovery.parse("HTTP/1.1 200 OK\r\nLOCATION: http://10.23.45.13:1871/\r\nST: urn:lge:device:tv:1\r\n"
                + "USN: uuid:00000000-0001::urn:lge:device:tv:1\r\n\r\n", "10.23.45.13");
        check(description != null && Discovery.LG_INFO.equals(description.kind) && "http://10.23.45.13:1871/".equals(description.location),
                "Discovery: an LG's device-description answer recognised");
    }

    // ------------------------------------------------------------------ stand-ins

    static final class Probe implements RemoteSession.Listener {
        final AtomicReference<RemoteSession.Snapshot> last = new AtomicReference<RemoteSession.Snapshot>();
        final List<String> history = new ArrayList<String>();
        volatile String savedTvs, savedSelected;

        @Override public void changed(RemoteSession.Snapshot snapshot) {
            last.set(snapshot);
            synchronized (history) { history.add(snapshot.state + ": " + snapshot.message); }
        }

        @Override public void save(String tvs, String selected) {
            savedTvs = tvs;
            savedSelected = selected;
        }

        RemoteSession.Snapshot await(RemoteSession.State state, String text, int millis) throws InterruptedException {
            long deadline = System.currentTimeMillis() + millis;
            while (System.currentTimeMillis() < deadline) {
                RemoteSession.Snapshot s = last.get();
                if (s != null && s.state == state && (text == null || s.message.contains(text))) return s;
                Thread.sleep(20);
            }
            RemoteSession.Snapshot s = last.get();
            throw new AssertionError("FAIL waiting for " + state + " \"" + text + "\"; last " + (s == null ? "none" : s.state + ": " + s.message)
                    + "\nhistory: " + history);
        }

        boolean said(String text) {
            synchronized (history) {
                for (String line : history) if (line.contains(text)) return true;
            }
            return false;
        }

        boolean seen(RemoteSession.State state) {
            synchronized (history) {
                for (String line : history) if (line.startsWith(state + ":")) return true;
            }
            return false;
        }
    }

    private static int control;

    static Map<String, Object> post(String path, String body) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL("http://127.0.0.1:" + control + path).openConnection();
        c.setRequestMethod("POST");
        c.setDoOutput(true);
        byte[] data = body.getBytes(StandardCharsets.UTF_8);
        c.setFixedLengthStreamingMode(data.length);
        try (OutputStream out = c.getOutputStream()) { out.write(data); }
        return Json.object(Json.parse(read(c.getInputStream())));
    }

    static List<Map<String, Object>> events(String kind) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL("http://127.0.0.1:" + control + "/state").openConnection();
        List<Map<String, Object>> out = new ArrayList<Map<String, Object>>();
        for (Object event : Json.array(Json.object(Json.parse(read(c.getInputStream()))).get("events"))) {
            Map<String, Object> e = Json.object(event);
            if (kind == null || kind.equals(e.get("kind"))) out.add(e);
        }
        return out;
    }

    static List<String> field(String kind, String name) throws Exception {
        List<String> out = new ArrayList<String>();
        for (Map<String, Object> e : events(kind)) out.add(String.valueOf(e.get(name)));
        return out;
    }

    /** The app ids the stand-in LG was asked to open, in order. */
    static List<String> lgLaunches() throws Exception {
        List<String> out = new ArrayList<String>();
        for (Map<String, Object> e : events("lg-request"))
            if ("system.launcher/launch".equals(e.get("uri"))) out.add(String.valueOf(Json.object(e.get("payload")).get("id")));
        return out;
    }

    static String lgPower() throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL("http://127.0.0.1:" + control + "/state").openConnection();
        return String.valueOf(Json.object(Json.object(Json.parse(read(c.getInputStream()))).get("lg")).get("power"));
    }

    static List<String> awaitField(String kind, String name, int count, int millis) throws Exception {
        long deadline = System.currentTimeMillis() + millis;
        List<String> got = field(kind, name);
        while (got.size() < count && System.currentTimeMillis() < deadline) {
            Thread.sleep(25);
            got = field(kind, name);
        }
        return got;
    }

    static String read(InputStream in) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] b = new byte[4096];
        int n;
        while ((n = in.read(b)) > 0) out.write(b, 0, n);
        in.close();
        return new String(out.toByteArray(), StandardCharsets.UTF_8);
    }

    /**
     * Android forbids network use on the screen's thread (NetworkOnMainThreadException), which a desktop JVM
     * does not. This net records any connect, read or write made on the thread that drives the session.
     */
    static final class GuardedNet implements RemoteNet {
        static volatile Thread screen;
        static final List<String> violations = Collections.synchronizedList(new ArrayList<String>());
        static final List<String> wakeUps = Collections.synchronizedList(new ArrayList<String>());

        static void guard(String what) {
            if (Thread.currentThread() != screen) return;
            StringBuilder where = new StringBuilder(what);
            for (StackTraceElement e : new Throwable().getStackTrace())
                if (e.getClassName().startsWith("com.reelmedia.reel.remote.") && !e.getClassName().contains("RemoteTest")) {
                    where.append(" in ").append(e.getClassName().substring("com.reelmedia.reel.remote.".length())).append('.').append(e.getMethodName());
                    break;
                }
            violations.add(where.toString());
        }

        @Override public Socket tcp(String address, int port, int timeoutMillis) throws IOException {
            guard("connect");
            Socket socket = new Socket() {
                @Override public OutputStream getOutputStream() throws IOException {
                    return new FilterOutputStream(super.getOutputStream()) {
                        @Override public void write(int b) throws IOException { guard("write"); out.write(b); }
                        @Override public void write(byte[] b, int off, int len) throws IOException { guard("write"); out.write(b, off, len); }
                    };
                }
                @Override public InputStream getInputStream() throws IOException {
                    return new FilterInputStream(super.getInputStream()) {
                        @Override public int read() throws IOException { guard("read"); return in.read(); }
                        @Override public int read(byte[] b, int off, int len) throws IOException { guard("read"); return in.read(b, off, len); }
                    };
                }
            };
            try {
                if (!"127.0.0.1".equals(address)) throw new IOException("Stand-in connections must use loopback");
                socket.connect(new InetSocketAddress(address, port), timeoutMillis);
                socket.setTcpNoDelay(true);
                return socket;
            } catch (IOException | RuntimeException error) {
                socket.close();
                throw error;
            }
        }

        /**
         * Searches go out as usual (to the stand-in's SSDP port). Wake-on-LAN packets are kept here instead of
         * broadcast on the real network: each is recorded, and the network-wide ones are handed to the stand-in
         * LG, as a real network would deliver them.
         */
        @Override public DatagramSocket udp() throws IOException {
            guard("udp");
            return new DatagramSocket() {
                @Override public void send(DatagramPacket p) throws IOException {
                    byte[] d = p.getData();
                    boolean magic = p.getLength() == 102;
                    for (int i = 0; magic && i < 6; i++) magic = d[p.getOffset() + i] == (byte) 0xFF;
                    if (!magic) {
                        if (!p.getAddress().isLoopbackAddress()) throw new IOException("Stand-in discovery must use loopback");
                        super.send(p);
                        return;
                    }
                    StringBuilder mac = new StringBuilder();
                    for (int i = 6; i < 12; i++) mac.append(i > 6 ? ":" : "").append(String.format("%02x", d[p.getOffset() + i] & 0xFF));
                    String target = p.getAddress().getHostAddress() + ":" + p.getPort();
                    wakeUps.add(mac + " " + target);
                    if (!target.equals("255.255.255.255:9")) return;
                    try {
                        post("/lg/wake", Json.write(Json.map("mac", mac.toString())));
                    } catch (Exception error) {
                        throw new IOException(error);
                    }
                }
            };
        }
        @Override public void discoveryStarted() { }
        @Override public void discoveryFinished() { }
    }

    static RemoteSession session(Probe probe, String saved, String selected, int roku, int lgSecure, int lgPlain, int ssdp) {
        RemoteSession s = new RemoteSession(new GuardedNet(), probe, saved, selected);
        s.rokuPort = roku;
        s.lgSecurePort = lgSecure;
        s.lgPlainPort = lgPlain;
        s.searchMillis = 1200;
        s.searchTarget = new InetSocketAddress("127.0.0.1", ssdp);
        return s;
    }

    static Tv tvNamed(RemoteSession.Snapshot s, String kind) {
        for (Tv tv : s.tvs) if (tv.kind.equals(kind)) return tv;
        throw new AssertionError("FAIL no " + kind + " in " + s.tvs.size() + " TVs");
    }

    static void standins(int controlPort, int roku, int lgSecure, int lgPlain, int ssdp) throws Exception {
        control = controlPort;
        http();
        Lan.loopbackForTests = true;
        GuardedNet.screen = Thread.currentThread();  // This thread plays the phone's screen.
        RemoteSession.State READY = RemoteSession.State.READY;
        post("/set", "{\"roku_mode\":\"default\",\"lg_prompt\":\"manual\"}");

        // A first open with nothing saved searches the Wi-Fi and finds both TVs.
        Probe probe = new Probe();
        RemoteSession s = session(probe, null, null, roku, lgSecure, lgPlain, ssdp);
        s.open();
        RemoteSession.Snapshot snap = probe.await(READY, null, 8000);
        List<String> sts = field("ssdp-search", "st");
        check(snap.tvs.size() == 2 && sts.contains("roku:ecp") && sts.contains("urn:lge-com:service:webos-second-screen:1")
                && !field("ssdp-search", "well_formed").contains("false"), "Search: SSDP finds the Roku and the LG");
        Tv rokuTv = tvNamed(snap, Tv.ROKU), lgTv = tvNamed(snap, Tv.LG);
        check("roku:X00STANDIN01".equals(rokuTv.id) && "Stand-in Roku".equals(rokuTv.name) && rokuTv.macs().contains("02:00:00:00:00:11")
                && "webOS TV Sample".equals(lgTv.name) && "TestModelB".equals(lgTv.model), "Search: TVs named, Roku wake address learned");
        check(sts.contains("urn:lge:device:tv:1") && lgTv.macs().containsAll(Arrays.asList("02:00:00:00:00:12", "02:00:00:00:00:13"))
                && lgTv.macs().size() == 2, "Search: the LG's wake addresses read from its description (Bluetooth left out) " + lgTv.macs());
        check(snap.selected == rokuTv && field("lg-prompt", "kind").isEmpty(), "Search: first TV chosen; the LG is not asked anything yet");

        // Every Roku button, in order, as ECP keypresses with no body.
        post("/clear", "{}");
        Key[] rokuKeys = {Key.UP, Key.DOWN, Key.LEFT, Key.RIGHT, Key.OK, Key.BACK, Key.HOME, Key.MENU, Key.PLAY_PAUSE, Key.REWIND,
                Key.FAST_FORWARD, Key.VOLUME_UP, Key.VOLUME_DOWN, Key.MUTE};
        for (Key key : rokuKeys) { s.press(key); Thread.sleep(30); }
        List<String> sent = awaitField("roku-key", "key", rokuKeys.length, 5000);
        check(sent.equals(Arrays.asList("Up", "Down", "Left", "Right", "Select", "Back", "Home", "Info", "Play", "Rev", "Fwd",
                "VolumeUp", "VolumeDown", "VolumeMute")) && !field("roku-key", "empty_body").contains("false"),
                "Roku: all 14 buttons arrive in order as ECP keypresses");

        post("/clear", "{}");
        s.text("Hi 5\u20ac");
        s.backspace();
        s.enter();
        sent = awaitField("roku-key", "key", 7, 5000);
        check(sent.equals(Arrays.asList("Lit_H", "Lit_i", "Lit_%20", "Lit_5", "Lit_%E2%82%AC", "Backspace", "Enter")), "Roku: typing, backspace and enter");

        post("/clear", "{}");
        s.press(Key.POWER);
        probe.await(READY, "off", 4000);
        s.press(Key.POWER);
        probe.await(READY, "on", 4000);
        check(awaitField("roku-key", "key", 2, 3000).equals(Arrays.asList("PowerOff", "PowerOn")), "Roku: power turns it off, then on");

        // Held buttons: twenty presses 40 ms apart all arrive, in order.
        post("/clear", "{}");
        for (int i = 0; i < 20; i++) { s.press(i % 2 == 0 ? Key.VOLUME_UP : Key.VOLUME_DOWN); Thread.sleep(40); }
        sent = awaitField("roku-key", "key", 20, 5000);
        boolean alternating = sent.size() == 20;
        for (int i = 0; alternating && i < 20; i++) alternating = sent.get(i).equals(i % 2 == 0 ? "VolumeUp" : "VolumeDown");
        check(alternating, "Roku: a held button's repeats all arrive, in order");

        // Limited mode: explained up front and on each refused button; recovers once changed.
        post("/set", "{\"roku_mode\":\"limited\"}");
        s.select(rokuTv.id);
        snap = probe.await(RemoteSession.State.NEEDS_SETTING, "Control by mobile apps > Network access", 4000);
        post("/clear", "{}");
        s.press(Key.HOME);
        Thread.sleep(300);
        check(probe.last.get().state == RemoteSession.State.NEEDS_SETTING && field("roku-refused", "key").equals(Arrays.asList("Home"))
                && snap.message.contains("Default"), "Roku: Limited mode explained, with the setting to change");
        post("/set", "{\"roku_mode\":\"default\"}");
        s.press(Key.HOME);
        probe.await(READY, null, 4000);
        check(field("roku-key", "key").equals(Arrays.asList("Home")), "Roku: buttons work as soon as the setting allows them");

        // A busy Roku now and then leaves a request unanswered: asking about it is tried again; a button is not.
        post("/set", "{\"roku_drop\":1}");
        post("/clear", "{}");
        probe.last.set(null);
        s.close();
        s.select(rokuTv.id);
        probe.await(READY, "Stand-in Roku", 6000);
        check(field("roku-dropped", "path").size() == 1 && field("roku-info", "kind").size() == 1,
                "Roku: an unanswered question is asked again, and it connects");
        post("/set", "{\"roku_drop\":1}");
        post("/clear", "{}");
        s.press(Key.HOME);
        probe.await(RemoteSession.State.UNREACHABLE, "Roku TV is not answering", 6000);
        s.press(Key.HOME);
        probe.await(READY, null, 6000);
        check(field("roku-dropped", "path").equals(Arrays.asList("/keypress/Home")) && field("roku-key", "key").equals(Arrays.asList("Home")),
                "Roku: an unanswered button is not sent twice; the next press works");

        // Apps: each opens by the channel id the Roku lists for it, with no button presses.
        post("/clear", "{}");
        for (App app : App.values()) { s.launch(app); probe.await(READY, "Opening " + app.label + " on Stand-in Roku", 5000); }
        check(field("roku-launch", "app").equals(Arrays.asList("dev", "12", "837", "291097", "593099", "31440", "151908"))
                && !field("roku-launch", "empty_body").contains("false") && field("roku-key", "key").isEmpty(),
                "Roku: all seven apps open, including Reel in the developer slot");
        post("/set", "{\"roku_power\":\"DisplayOff\"}");
        post("/clear", "{}");
        s.launch(App.NETFLIX);
        probe.await(READY, "Opening Netflix", 5000);
        check(field("roku-key", "key").equals(Arrays.asList("PowerOn")) && field("roku-launch", "power").equals(Arrays.asList("PowerOn")),
                "Roku: a TV in standby has its screen turned on, then the app opens");
        // Limited mode refuses buttons (so the screen-on key too) but still opens apps.
        post("/set", "{\"roku_mode\":\"limited\",\"roku_power\":\"DisplayOff\"}");
        post("/clear", "{}");
        s.launch(App.YOUTUBE);
        probe.await(READY, "Opening YouTube", 5000);
        check(field("roku-launch", "app").equals(Arrays.asList("837")) && field("roku-refused", "key").equals(Arrays.asList("PowerOn")),
                "Roku: Limited mode still opens apps");
        post("/set", "{\"roku_mode\":\"default\",\"roku_power\":\"PowerOn\"}");
        // Not installed, or installed under another id.
        post("/set", "{\"roku_apps\":{\"12\":\"Netflix\",\"777\":\"Disney Plus\",\"dev\":\"Another Developer App\"}}");
        post("/clear", "{}");
        s.launch(App.PEACOCK);
        probe.await(RemoteSession.State.FAILED, "Peacock is not on Stand-in Roku. Add it from the Roku's Streaming Store", 5000);
        s.launch(App.REEL);
        probe.await(RemoteSession.State.FAILED, "Reel is not on Stand-in Roku. Install the Reel TV app", 5000);
        check(field("roku-launch", "app").isEmpty() && field("roku-launch-missing", "app").isEmpty(),
                "Roku: Reel leaves the developer slot alone if it holds a different app");
        s.launch(App.DISNEY_PLUS);
        probe.await(READY, "Opening Disney+", 5000);
        check(field("roku-launch", "app").equals(Arrays.asList("777")) && field("roku-launch-missing", "app").isEmpty(),
                "Roku: an app it does not have is explained and not sent; one under another id is found by name");
        // A Roku that will not list its apps: the known channel ids are tried as they are.
        post("/set", "{\"roku_list_apps\":false}");
        post("/clear", "{}");
        s.launch(App.REEL);
        probe.await(RemoteSession.State.FAILED, "The Roku TV would not list its apps, so Reel could not be found", 5000);
        check(field("roku-launch", "app").isEmpty() && field("roku-launch-missing", "app").isEmpty(),
                "Roku: Reel checks which app is installed before using the developer slot");
        s.launch(App.NETFLIX);
        probe.await(READY, "Opening Netflix", 5000);
        s.launch(App.PEACOCK);
        probe.await(RemoteSession.State.FAILED, "Peacock is not on", 5000);
        check(field("roku-launch", "app").equals(Arrays.asList("12")) && field("roku-launch-missing", "app").equals(Arrays.asList("593099")),
                "Roku: without its app list the known channel id is tried, and a missing app still explained");
        post("/set", "{\"reset_apps\":true}");

        // LG, first time: the TV asks; nothing works until Allow; then the key is kept.
        post("/clear", "{}");
        s.select(lgTv.id);
        probe.await(RemoteSession.State.WAITING_FOR_ALLOW, "Choose Allow", 6000);
        post("/lg/allow", "{}");
        probe.await(READY, null, 6000);
        check(probe.savedTvs.contains("stand-in-key-") && field("lg-register", "signed").get(0).equals("false")
                && field("lg-prompt", "kind").size() == 1, "LG: Allow on the TV once; its key is kept on the phone");
        List<Map<String, Object>> requests = events("lg-request");
        check(requests.size() >= 3 && "system/getSystemInfo".equals(requests.get(0).get("uri"))
                && field("lg-request", "uri").contains("com.webos.service.networkinput/getPointerInputSocket")
                && field("lg-request", "uri").contains("com.webos.service.connectionmanager/getinfo")
                && lgTv.macs().contains("02:00:00:00:00:12") && !lgTv.macs().contains("00:00:00:00:00:00"),
                "LG: system info first, button socket opened, wake address learned (blank one ignored)");

        post("/clear", "{}");
        Key[] lgKeys = {Key.UP, Key.DOWN, Key.LEFT, Key.RIGHT, Key.OK, Key.BACK, Key.HOME, Key.MENU, Key.PLAY, Key.PAUSE, Key.REWIND,
                Key.FAST_FORWARD, Key.VOLUME_UP, Key.VOLUME_DOWN, Key.MUTE};
        for (Key key : lgKeys) { s.press(key); Thread.sleep(30); }
        sent = awaitField("lg-button", "name", lgKeys.length, 5000);
        check(sent.equals(Arrays.asList("UP", "DOWN", "LEFT", "RIGHT", "ENTER", "BACK", "HOME", "MENU", "PLAY", "PAUSE", "REWIND",
                "FASTFORWARD", "VOLUMEUP", "VOLUMEDOWN", "MUTE")) && !field("lg-button", "well_formed").contains("false")
                && field("lg-connect", "kind").isEmpty(), "LG: all 15 buttons arrive in order on one connection (TV pings answered)");

        post("/clear", "{}");
        s.text("abc");
        s.backspace();
        s.enter();
        List<String> uris = awaitField("lg-request", "uri", 3, 4000);
        check(uris.equals(Arrays.asList("com.webos.service.ime/insertText", "com.webos.service.ime/deleteCharacters",
                "com.webos.service.ime/sendEnterKey")) && events("lg-request").get(0).get("payload").toString().contains("abc"),
                "LG: typing, backspace and enter go to the TV's keyboard");

        // Apps on the LG: looked up in its launcher, by id or (for those without a published id) by title.
        post("/clear", "{}");
        App[] lgApps = {App.REEL, App.NETFLIX, App.YOUTUBE, App.DISNEY_PLUS, App.PEACOCK, App.PARAMOUNT_PLUS};
        for (App app : lgApps) { s.launch(app); probe.await(READY, "Opening " + app.label + " on webOS TV Sample", 5000); }
        check(lgLaunches().equals(Arrays.asList("com.reelmedia.tv", "netflix", "youtube.leanback.v4", "com.disney.disneyplus-prod", "com.standin.peacock",
                "com.standin.paramountplus")) && field("lg-request", "uri").contains("com.webos.applicationManager/listLaunchPoints")
                && field("lg-connect", "kind").isEmpty(), "LG: all six apps open, including the installed Reel app");
        post("/set", "{\"lg_apps\":[[\"netflix\",\"Netflix\"]]}");
        post("/clear", "{}");
        s.launch(App.PEACOCK);
        probe.await(RemoteSession.State.FAILED, "Peacock is not on webOS TV Sample. Add it from the Apps store", 5000);
        s.launch(App.DISNEY_PLUS);
        probe.await(RemoteSession.State.FAILED, "Disney+ is not on", 5000);
        s.launch(App.REEL);
        probe.await(RemoteSession.State.FAILED, "Reel is not on webOS TV Sample. Install the Reel TV app", 5000);
        check(lgLaunches().equals(Arrays.asList("com.disney.disneyplus-prod", "com.reelmedia.tv")),
                "LG: an app it does not have is explained (only a known id is tried)");
        post("/set", "{\"reset_apps\":true,\"lg_list_apps\":false}");
        post("/clear", "{}");
        s.launch(App.NETFLIX);
        probe.await(READY, "Opening Netflix", 5000);
        s.launch(App.REEL);
        probe.await(READY, "Opening Reel", 5000);
        s.launch(App.PARAMOUNT_PLUS);
        probe.await(RemoteSession.State.FAILED, "would not list its apps", 5000);
        check(lgLaunches().equals(Arrays.asList("netflix", "com.reelmedia.tv")), "LG: without its app list the known ids still work; the rest are explained");
        post("/set", "{\"reset_apps\":true}");

        // Power off. The TV then takes a moment to shut down, still saying "Active" meanwhile, as some firmware does.
        post("/set", "{\"lg_shutdown_seconds\":1.5,\"lg_boot_seconds\":1.0}");
        post("/clear", "{}");
        s.press(Key.POWER);
        probe.await(READY, "Turning the LG TV off", 4000);
        check(field("lg-request", "uri").equals(Arrays.asList("com.webos.service.tvpower/power/getPowerState", "system/turnOff")),
                "LG: power reads the TV's state, then turns it off");

        // Straight back on while it shuts down: the press means "on" whatever the TV says, and wake-ups go out
        // until the TV has gone off and come back (it ignores the ones sent while it is still shutting down).
        GuardedNet.wakeUps.clear();
        long pressed = System.currentTimeMillis();
        s.press(Key.POWER);
        probe.await(READY, "The LG TV is on", 15000);
        long took = System.currentTimeMillis() - pressed;
        List<String> accepted = field("lg-wake", "accepted");
        check(probe.said("CONNECTING: Turning the LG TV on") && accepted.contains("false") && accepted.contains("true")
                && "Active".equals(lgPower()) && Collections.frequency(field("lg-request", "uri"), "system/turnOff") == 1,
                "LG: off, then straight back on: keeps waking it through its shutdown until it is on (" + took + " ms)");
        check(GuardedNet.wakeUps.containsAll(Arrays.asList("02:00:00:00:00:12 255.255.255.255:9", "02:00:00:00:00:12 255.255.255.255:7",
                "02:00:00:00:00:12 127.0.0.1:9", "02:00:00:00:00:13 255.255.255.255:9")) && field("lg-prompt", "kind").isEmpty()
                && field("lg-register", "with_key").contains("true"),
                "LG: wake-ups to every address it has, broadcast and direct, ports 9 and 7; reconnects with its kept key");

        post("/clear", "{}");
        post("/set", "{\"lg_power\":\"Screen Off\"}");
        s.press(Key.POWER);
        probe.await(READY, "screen on", 6000);
        check(field("lg-request", "uri").contains("com.webos.service.tvpower/power/turnOnScreen")
                && !field("lg-request", "uri").contains("system/turnOff"), "LG: a TV with only its screen off gets its screen back");
        post("/set", "{\"lg_power\":\"Active\"}");

        // A new session (the app reopened) remembers both TVs, the choice and the LG's key.
        s.shutdown();
        Probe again = new Probe();
        post("/clear", "{}");
        RemoteSession s2 = session(again, probe.savedTvs, probe.savedSelected, roku, lgSecure, lgPlain, ssdp);
        s2.open();
        snap = again.await(READY, null, 6000);
        check(snap.tvs.size() == 2 && snap.selected.isRoku() == false && field("lg-prompt", "kind").isEmpty()
                && field("ssdp-search", "st").isEmpty(), "Reopen: TVs, choice and LG key remembered; no search, no question");

        // Switching away while the LG waits for an answer nobody gives does not hold up the Roku.
        post("/lg/forget", "{}");
        post("/set", "{\"lg_prompt\":\"manual\"}");
        s2.close();
        s2.select(tvNamed(snap, Tv.LG).id);
        again.await(RemoteSession.State.WAITING_FOR_ALLOW, null, 6000);
        long started = System.currentTimeMillis();
        s2.select(tvNamed(snap, Tv.ROKU).id);
        again.await(READY, "Stand-in Roku", 4000);
        check(System.currentTimeMillis() - started < 3000, "LG: choosing another TV during the question takes effect at once");
        post("/lg/decline", "{}");

        // Declined on the TV: explained; buttons ask again.
        post("/set", "{\"lg_prompt\":\"decline\"}");
        s2.select(tvNamed(snap, Tv.LG).id);
        again.await(RemoteSession.State.FAILED, "did not allow this phone", 6000);
        post("/set", "{\"lg_prompt\":\"auto\"}");
        post("/clear", "{}");
        s2.press(Key.HOME);
        check(awaitField("lg-button", "name", 1, 6000).equals(Arrays.asList("HOME")) && field("lg-prompt", "kind").size() == 1,
                "LG: declined is explained; the next button asks again and then works");

        // A TV that rejects a vendor identity should need a single registration request.
        post("/lg/forget", "{}");
        post("/set", "{\"lg_reject_signed\":true}");
        s2.close();
        post("/clear", "{}");
        again.last.set(null);
        s2.select(tvNamed(snap, Tv.LG).id);
        again.await(READY, null, 6000);
        List<Map<String, Object>> registers = events("lg-register");
        check(registers.size() == 1 && Boolean.FALSE.equals(registers.get(0).get("signed"))
                && Json.array(registers.get(0).get("permissions")).contains("CONTROL_MOUSE_AND_KEYBOARD"), "LG: prompt without a vendor identity");
        post("/set", "{\"lg_reject_signed\":false}");
        s2.shutdown();

        // Older firmware without TLS: port 3000, found by address.
        Probe plain = new Probe();
        RemoteSession s3 = session(plain, null, null, closedPort(), closedPort(), lgPlain, ssdp);
        post("/clear", "{}");
        s3.add("127.0.0.1");
        snap = plain.await(READY, null, 8000);
        s3.press(Key.OK);
        check(snap.tvs.size() == 1 && Tv.LG.equals(snap.selected.kind) && awaitField("lg-button", "name", 1, 4000).equals(Arrays.asList("ENTER"))
                && field("lg-connect", "secure").contains("false") && !field("lg-connect", "secure").contains("true"),
                "LG: found by address and reached on the unencrypted port of older firmware");
        s3.shutdown();

        // Nothing at the address: said plainly.
        Probe none = new Probe();
        Tv gone = new Tv(Tv.ROKU, "roku:gone", "Gone", "127.0.0.1");
        gone.port = closedPort();
        RemoteSession s4 = session(none, null, null, closedPort(), closedPort(), closedPort(), closedPort());
        s4.searchMillis = 300;
        s4.add("127.0.0.1");
        RemoteSession.Snapshot nothing = none.await(RemoteSession.State.FAILED, "No Roku or LG TV answered", 6000);
        check(nothing.message.endsWith("(Roku: refused; LG: refused)"), "Add by address: says why each kind of TV did not answer: " + nothing.message);
        s4.add("203.0.113.19");
        none.await(RemoteSession.State.FAILED, "private IPv4 address", 3000);
        check(true, "Add by address: nothing answering, and internet addresses, explained");
        s4.shutdown();

        // Added by hand while the first search is still listening (and hears nothing, as when a router
        // blocks multicast): the TV is reached once, and the empty search does not cover up that it is ready.
        Probe early = new Probe();
        RemoteSession s6 = session(early, null, null, roku, lgSecure, lgPlain, closedPort());
        s6.open();
        s6.add("127.0.0.1");
        snap = early.await(READY, null, 6000);
        Thread.sleep(1600);  // The search (1.2 s) is over.
        int connects = 0;
        synchronized (early.history) { for (String line : early.history) if (line.startsWith("CONNECTING: Connecting to")) connects++; }
        RemoteSession.Snapshot after = early.last.get();
        check(snap.tvs.size() == 2 && connects == 1 && after.state == READY && !after.searching && after.message.contains("Stand-in Roku")
                && !after.message.startsWith("No TVs answered"),
                "Add by address during the first search: one connection, still shown as ready (" + connects + " connects; \""
                        + after.message + "\")");
        s6.shutdown();

        // Off for a while, and the remote opened again since: it says the TV is not answering, and the power
        // button wakes it.
        post("/set", "{\"lg_power\":\"Off\",\"lg_prompt\":\"auto\"}");
        Probe later = new Probe();
        RemoteSession s7 = session(later, again.savedTvs, lgTv.id, roku, lgSecure, lgPlain, ssdp);
        s7.open();
        later.await(RemoteSession.State.UNREACHABLE, "power button tries to wake it", 8000);
        post("/clear", "{}");
        s7.press(Key.POWER);
        later.await(RemoteSession.State.CONNECTING, "Turning the LG TV on", 6000);
        s7.press(Key.POWER);  // Impatient: pressed again while it starts up.
        later.await(READY, "The LG TV is on", 15000);
        Thread.sleep(800);
        check(later.said("Turning the LG TV on") && field("lg-wake", "accepted").get(0).equals("true") && "Active".equals(lgPower())
                && !field("lg-request", "uri").contains("system/turnOff"),
                "LG: off for a while: the power button wakes it (a second press while it starts up does not turn it back off)");

        // Turned off with its own remote while this phone was still connected: the press wakes it at once
        // rather than trying to turn off a TV that is already off.
        post("/set", "{\"lg_power\":\"Off\"}");
        post("/clear", "{}");
        later.last.set(null);  // It already says "on" from before.
        s7.press(Key.POWER);
        later.await(READY, "The LG TV is on", 15000);
        check(field("lg-wake", "accepted").contains("true") && !field("lg-request", "uri").contains("system/turnOff"),
                "LG: turned off by its own remote: one press turns it back on");
        s7.shutdown();

        // Firmware that will not say its hardware addresses, added by address (so no search heard it): the
        // remote reads them from the TV's own description instead.
        post("/set", "{\"lg_getinfo\":\"refuse\"}");
        post("/clear", "{}");
        Probe described = new Probe();
        RemoteSession s8 = session(described, null, null, closedPort(), lgSecure, lgPlain, ssdp);
        s8.lgWakeMillis = 2500;
        s8.add("127.0.0.1");
        snap = described.await(READY, null, 8000);
        Tv refusing = tvNamed(snap, Tv.LG);
        check(field("lg-request", "uri").contains("com.webos.service.connectionmanager/getinfo") && field("ssdp-search", "st").contains("urn:lge:device:tv:1")
                && refusing.macs().containsAll(Arrays.asList("02:00:00:00:00:12", "02:00:00:00:00:13")) && described.savedTvs.contains("02:00:00:00:00:12"),
                "LG: wake address read from the TV's description when the TV will not say it, and kept");

        // "Turn on via Wi-Fi" off on the TV: the wake-ups go unanswered, and the remote names the setting.
        post("/set", "{\"lg_wakeable\":false,\"lg_power\":\"Off\"}");
        post("/clear", "{}");
        s8.press(Key.POWER);
        described.await(RemoteSession.State.UNREACHABLE, "TV On With Mobile", 10000);
        check(field("lg-wake", "accepted").size() >= 2 && !field("lg-wake", "accepted").contains("true") && "Off".equals(lgPower()),
                "LG: a TV that ignores wake-ups is explained, with the setting to check");
        s8.shutdown();

        // Nothing known that could wake it (the TV said nothing, and no description answered): said plainly.
        post("/set", "{\"lg_wakeable\":true,\"lg_power\":\"Active\"}");
        Probe unknown = new Probe();
        RemoteSession s9 = session(unknown, null, null, closedPort(), lgSecure, lgPlain, closedPort());
        s9.add("127.0.0.1");
        snap = unknown.await(READY, null, 8000);
        post("/set", "{\"lg_power\":\"Off\"}");
        post("/clear", "{}");
        s9.press(Key.POWER);
        unknown.await(RemoteSession.State.UNREACHABLE, "does not know how to wake it", 8000);
        check(tvNamed(snap, Tv.LG).macs().isEmpty() && field("lg-wake", "mac").isEmpty(), "LG: no wake address known: says how to give it one");
        s9.shutdown();
        post("/set", "{\"lg_getinfo\":\"answer\",\"lg_power\":\"Active\"}");

        // The chosen TV stops answering: the search that follows (it may have a new address) finds nothing,
        // and what went wrong stays on screen instead of a general "No TVs answered".
        Probe quiet = new Probe();
        Tv away = new Tv(Tv.ROKU, "roku:away", "Away", "127.0.0.1");
        RemoteSession s10 = session(quiet, Tv.listToJson(Collections.singletonList(away)), away.id, closedPort(), closedPort(), closedPort(), closedPort());
        s10.searchMillis = 300;
        s10.open();
        quiet.await(RemoteSession.State.UNREACHABLE, "Roku TV is not answering", 6000);
        Thread.sleep(1500);
        RemoteSession.Snapshot still = quiet.last.get();
        check(still.state == RemoteSession.State.UNREACHABLE && still.message.contains("Roku TV is not answering") && !quiet.said("No TVs answered")
                && !still.searching, "Unreachable TV: the search that follows does not cover up the reason (" + still.message + ")");
        s10.shutdown();

        // A flood (stuck TV) is capped instead of replayed later.
        Probe flood = new Probe();
        RemoteSession s5 = session(flood, probe.savedTvs, "roku:X00STANDIN01", roku, lgSecure, lgPlain, ssdp);
        s5.open();
        flood.await(READY, null, 4000);
        post("/clear", "{}");
        for (int i = 0; i < 60; i++) s5.press(Key.DOWN);
        Thread.sleep(1500);
        int arrived = field("roku-key", "key").size();
        check(arrived >= 1 && arrived <= RemoteSession.MAX_PENDING + 1, "Queue: a burst beyond what a TV can take is capped (" + arrived + " of 60)");
        s5.shutdown();

        check(GuardedNet.violations.isEmpty(), "Screen thread: no network use from select, close or shutdown (Android would crash) "
                + GuardedNet.violations);
    }

    /** Serves one canned reply on loopback; returns its port. The request it got goes into seen. */
    static int serveOnce(final String reply, final StringBuilder seen) throws Exception {
        final java.net.ServerSocket server = new java.net.ServerSocket(0, 1, java.net.InetAddress.getByName("127.0.0.1"));
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                try (java.net.ServerSocket s = server; Socket c = s.accept()) {
                    InputStream in = c.getInputStream();
                    StringBuilder head = new StringBuilder();
                    while (!head.toString().endsWith("\r\n\r\n")) {
                        int b = in.read();
                        if (b < 0) break;
                        head.append((char) b);
                    }
                    synchronized (seen) { seen.append(head); }
                    c.getOutputStream().write(reply.getBytes(StandardCharsets.ISO_8859_1));
                } catch (IOException ignored) {
                    // The test reports what it got.
                }
            }
        });
        t.setDaemon(true);
        t.start();
        return server.getLocalPort();
    }

    /** The small HTTP client the Roku and LG descriptions now use, against canned replies. */
    static void http() throws Exception {
        StringBuilder seen = new StringBuilder();
        Http.Reply r = Http.get(RemoteNet.DIRECT, "127.0.0.1", serveOnce("HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello", seen),
                "/query/device-info", 2000, 2000, 100);
        String request;
        synchronized (seen) { request = seen.toString(); }
        check(r.status == 200 && "hello".equals(r.body) && request.startsWith("GET /query/device-info HTTP/1.1\r\nHost: 127.0.0.1:")
                && request.contains("Connection: close\r\n"), "HTTP: a reply with a length read; the request is well formed");
        seen.setLength(0);
        r = Http.post(RemoteNet.DIRECT, "127.0.0.1", serveOnce("HTTP/1.1 403 Forbidden\r\nTransfer-Encoding: chunked\r\n\r\n"
                + "4;x=y\r\nnot \r\n7\r\nallowed\r\n0\r\n\r\n", seen), "/keypress/Home", 2000, 2000, 100);
        synchronized (seen) { request = seen.toString(); }
        check(r.status == 403 && "not allowed".equals(r.body) && request.startsWith("POST /keypress/Home HTTP/1.1\r\n")
                && request.contains("Content-Length: 0\r\n"), "HTTP: an empty POST, and a chunked refusal read");
        r = Http.get(RemoteNet.DIRECT, "127.0.0.1", serveOnce("HTTP/1.0 200 OK\r\nServer: x\r\n\r\n<root/>", new StringBuilder()), "/", 2000, 2000, 100);
        check(r.status == 200 && "<root/>".equals(r.body), "HTTP: a reply without a length read to its end");
        int refused = 0;
        try {
            Http.get(RemoteNet.DIRECT, "127.0.0.1", serveOnce("HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n", new StringBuilder()), "/", 2000, 2000, 100);
        } catch (IOException expected) { refused++; }
        try {
            Http.get(RemoteNet.DIRECT, "127.0.0.1", serveOnce("SSH-2.0-OpenSSH\r\n\r\n", new StringBuilder()), "/", 2000, 2000, 100);
        } catch (IOException expected) { refused++; }
        try {
            Http.get(RemoteNet.DIRECT, "127.0.0.1", 1, "/a b\r\nX: y", 2000, 2000, 100);
        } catch (IllegalArgumentException expected) { refused++; }
        check(refused == 3, "HTTP: oversized and non-HTTP replies refused; no header injection through the path");
        boolean noReply = false;
        try {
            Http.get(RemoteNet.DIRECT, "127.0.0.1", serveOnce("", new StringBuilder()), "/", 2000, 2000, 100);
        } catch (Http.NoReply expected) {
            noReply = "connected, but no reply".equals(Http.why(new TvException(TvException.Kind.UNREACHABLE, "m", expected)));
        }
        check(noReply, "HTTP: a TV that takes the connection and hangs up is told apart from one that refuses");
        check("refused".equals(Http.why(new java.net.ConnectException("x"))) && "no answer".equals(Http.why(new java.net.SocketTimeoutException()))
                && Http.why(new TvException(TvException.Kind.UNREACHABLE, "m", new java.net.SocketException("Permission denied")))
                .equals("blocked by the phone (Permission denied)"), "HTTP: failures named in a few words (the phone refusing shows as blocked)");

        // Android throws the phone's own refusal (a VPN) as a ConnectException, just like a TV's: told apart by its code.
        String android = "failed to connect to /10.23.45.11 (port 8060) from /:: (port 0) after 3000ms: connect failed: ";
        java.net.ConnectException vpn = new java.net.ConnectException(android + "EACCES (Permission denied)");
        java.net.ConnectException tv = new java.net.ConnectException(android + "ECONNREFUSED (Connection refused)");
        check("blocked by the phone (EACCES)".equals(Http.why(new TvException(TvException.Kind.UNREACHABLE, "m", vpn)))
                && "refused".equals(Http.why(tv))
                && "blocked by the phone (EPERM)".equals(Http.why(new java.net.ConnectException(android + "EPERM (Operation not permitted)"))),
                "Routes: the phone blocking a connection is told apart from the TV refusing it");
        Socket viaDefault = new Socket();
        int[] tried = new int[1];
        RemoteNet.Route fallback = () -> { tried[0]++; return viaDefault; };
        try {
            Socket got = RemoteNet.preferring(() -> { throw vpn; }, fallback);
            Socket noWifi = RemoteNet.preferring(null, fallback);
            Socket bindRefused = RemoteNet.preferring(() -> { throw new java.net.SocketException("Binding socket to network 101 failed: EPERM"); }, fallback);
            check(got == viaDefault && noWifi == viaDefault && bindRefused == viaDefault && tried[0] == 3,
                    "Routes: a Wi-Fi route the phone blocks (or no Wi-Fi) moves to the default route");
        } catch (IOException unexpected) {
            check(false, "Routes: a Wi-Fi route the phone blocks (or no Wi-Fi) moves to the default route (" + unexpected + ")");
        }
        tried[0] = 0;
        int finalAnswers = 0;
        try {
            RemoteNet.preferring(() -> { throw tv; }, fallback);
        } catch (IOException expected) { if (expected == tv) finalAnswers++; }
        java.net.SocketTimeoutException silent = new java.net.SocketTimeoutException("connect timed out");
        try {
            RemoteNet.preferring(() -> { throw silent; }, fallback);
        } catch (IOException expected) { if (expected == silent) finalAnswers++; }
        check(finalAnswers == 2 && tried[0] == 0, "Routes: a TV that refuses or stays silent is not asked again another way");
        String reason = null;
        try {
            RemoteNet.preferring(() -> { throw vpn; }, () -> { throw new java.net.SocketTimeoutException("connect timed out"); });
        } catch (IOException expected) {
            reason = Http.why(new TvException(TvException.Kind.UNREACHABLE, "m", expected));
        }
        check("no answer, and the Wi-Fi route blocked by the phone (EACCES)".equals(reason),
                "Routes: when the default route fails too, the reason still says the phone blocked the Wi-Fi route (" + reason + ")");
    }

    static int closedPort() throws Exception {
        try (java.net.ServerSocket socket = new java.net.ServerSocket(0, 1, java.net.InetAddress.getByName("127.0.0.1"))) {
            return socket.getLocalPort();
        }
    }
}
