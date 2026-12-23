package com.reelmedia.reel.remote;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Roku External Control Protocol over HTTP on port 8060 (Roku's documented local control API).
 * Since Roku OS 14.1 buttons need Settings > System > Advanced system settings >
 * Control by mobile apps to allow them; in "Limited" the Roku opens apps but refuses buttons.
 */
final class RokuController implements Controller {
    static final String LIMITED = "This Roku TV is set to refuse remote buttons from phones. On the TV, open Settings > System > "
            + "Advanced system settings > Control by mobile apps > Network access and choose Default. Default accepts "
            + "phones on your home network only.";
    /** Connecting: a Roku that is on takes the connection at once. */
    static final int TIMEOUT = 3000;
    /** Answering: a busy Roku can take seconds, and now and then leaves a request unanswered. */
    static final int REPLY_TIMEOUT = 8000;
    private static final Pattern FIELD = Pattern.compile("<([a-z0-9-]{1,40})>([^<]{0,200})</\\1>");
    private static final Pattern APP = Pattern.compile("<app\\s+id=\"([^\"]{1,128})\"([^>]{0,300})>([^<]{0,200})</app>");
    private final Tv tv;
    private final RemoteNet net;
    private final Events events;
    private volatile boolean answered;

    RokuController(Tv tv, RemoteNet net, Events events) {
        this.tv = tv;
        this.net = net;
        this.events = events;
    }

    /** The simple fields of /query/device-info. */
    static Map<String, String> parseDeviceInfo(String xml) {
        Map<String, String> out = new LinkedHashMap<String, String>();
        Matcher m = FIELD.matcher(xml);
        while (m.find()) if (!out.containsKey(m.group(1))) out.put(m.group(1), unescape(m.group(2).trim()));
        return out;
    }

    /** The streaming apps (type "appl") in /query/apps, id to name; inputs such as HDMI are left out. */
    static Map<String, String> parseApps(String xml) {
        Map<String, String> out = new LinkedHashMap<String, String>();
        Matcher m = APP.matcher(xml);
        while (m.find()) {
            String attributes = m.group(2);
            if (attributes.contains("type=\"") && !attributes.contains("type=\"appl\"")) continue;
            if (!out.containsKey(m.group(1))) out.put(m.group(1), unescape(m.group(3).trim()));
        }
        return out;
    }

    private static String unescape(String text) {
        return text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&apos;", "'").replace("&amp;", "&");
    }

    Map<String, String> deviceInfo(int connectMillis) throws TvException {
        Http.Reply reply;
        try {
            try {
                reply = Http.get(net, tv.address, tv.rokuPort(), "/query/device-info", connectMillis, REPLY_TIMEOUT, 256 * 1024);
            } catch (Http.NoReply dropped) {
                // Only asks, so asking again is safe (a button never is).
                reply = Http.get(net, tv.address, tv.rokuPort(), "/query/device-info", connectMillis, REPLY_TIMEOUT, 256 * 1024);
            }
        } catch (IOException error) {
            answered = false;
            throw new TvException(TvException.Kind.UNREACHABLE, "The Roku TV is not answering. Check that it is plugged in and on "
                    + "the same Wi-Fi as this phone.", error);
        }
        if (reply.status != 200) throw new TvException(TvException.Kind.FAILED, "The Roku TV gave an unexpected answer (" + reply.status + ").");
        return parseDeviceInfo(reply.body);
    }

    /** Learn the name and hardware addresses; returns the setting mode (e.g. "limited") or null. */
    private String learn(Map<String, String> info) {
        boolean changed = tv.addMac(info.get("wifi-mac")) | tv.addMac(info.get("ethernet-mac"));
        String name = first(info.get("user-device-name"), info.get("friendly-device-name"));
        if (name != null && !name.equals(tv.name)) { tv.name = name; changed = true; }
        String model = first(info.get("friendly-model-name"), info.get("model-name"));
        if (model != null && !model.equals(tv.model)) { tv.model = model; changed = true; }
        if (changed) events.tvChanged(tv);
        return info.get("ecp-setting-mode");
    }

    private static String first(String a, String b) {
        if (a != null && !a.trim().isEmpty()) return a.trim();
        return b != null && !b.trim().isEmpty() ? b.trim() : null;
    }

    static boolean limited(String mode) {
        return "limited".equalsIgnoreCase(mode) || "disabled".equalsIgnoreCase(mode);
    }

    @Override public String connect() throws TvException {
        String mode = learn(deviceInfo(TIMEOUT));
        answered = true;
        return limited(mode) ? LIMITED : null;
    }

    @Override public boolean connected() { return answered; }

    @Override public boolean supports(Key key) { return key == Key.POWER || key.roku != null; }

    /** POST /keypress/<name> with no body, as ECP requires. */
    void keypress(String name) throws TvException {
        int code;
        try {
            code = Http.post(net, tv.address, tv.rokuPort(), "/keypress/" + name, TIMEOUT, REPLY_TIMEOUT, 65536).status;
        } catch (IOException error) {
            answered = false;
            throw new TvException(TvException.Kind.UNREACHABLE, "The Roku TV is not answering. Check that it is on and on the same "
                    + "Wi-Fi as this phone.", error);
        }
        answered = true;
        if (code == 401 || code == 403) throw new TvException(TvException.Kind.ROKU_LIMITED, LIMITED);
        if (code == 404) throw new TvException(TvException.Kind.FAILED, "This Roku does not have that button.");
        if (code < 200 || code >= 300) throw new TvException(TvException.Kind.FAILED, "The Roku TV did not accept the button (" + code + ").");
    }

    @Override public void press(Key key) throws TvException {
        if (key == Key.POWER) { power(); return; }
        if (key.roku == null) throw new TvException(TvException.Kind.FAILED, "A Roku has no such button.");
        keypress(key.roku);
    }

    /** Lit_ followed by the character's UTF-8 bytes, percent-encoded except letters and digits. */
    static String literal(int codePoint) {
        StringBuilder out = new StringBuilder("Lit_");
        for (byte b : new String(Character.toChars(codePoint)).getBytes(StandardCharsets.UTF_8)) {
            int v = b & 0xFF;
            if ((v >= 'a' && v <= 'z') || (v >= 'A' && v <= 'Z') || (v >= '0' && v <= '9')) out.append((char) v);
            else out.append('%').append(Character.toUpperCase(Character.forDigit(v >> 4, 16))).append(Character.toUpperCase(Character.forDigit(v & 15, 16)));
        }
        return out.toString();
    }

    @Override public void text(String text) throws TvException {
        for (int i = 0; i < text.length(); ) {
            int codePoint = text.codePointAt(i);
            i += Character.charCount(codePoint);
            if (codePoint < 0x20) continue;
            keypress(literal(codePoint));
        }
    }

    /** The Roku's power mode ("PowerOn", "DisplayOff", ...), or null if it would not say. */
    private String learnQuietly() throws TvException {
        try {
            Map<String, String> info = deviceInfo(TIMEOUT);
            learn(info);
            return info.get("power-mode");
        } catch (TvException other) {
            if (other.kind == TvException.Kind.UNREACHABLE) throw other;
            return null;
        }
    }

    /** The apps on this Roku, or null if it would not say (the known channel id is then tried as it is). */
    private Map<String, String> installedApps() throws TvException {
        Http.Reply reply;
        try {
            try {
                reply = Http.get(net, tv.address, tv.rokuPort(), "/query/apps", TIMEOUT, REPLY_TIMEOUT, 256 * 1024);
            } catch (Http.NoReply dropped) {
                reply = Http.get(net, tv.address, tv.rokuPort(), "/query/apps", TIMEOUT, REPLY_TIMEOUT, 256 * 1024);
            }
        } catch (IOException error) {
            answered = false;
            throw new TvException(TvException.Kind.UNREACHABLE, "The Roku TV is not answering. Check that it is on and on the same "
                    + "Wi-Fi as this phone.", error);
        }
        answered = true;
        return reply.status == 200 ? parseApps(reply.body) : null;
    }

    /**
     * POST /launch/<channel id>. Roku allows this even while "Control by mobile apps" is Limited, which
     * refuses buttons; its own list says whether the app is there, and under which id.
     */
    @Override public String launch(App app) throws TvException {
        Map<String, String> installed = installedApps();
        if (installed == null && app.roku == null)
            throw new TvException(TvException.Kind.FAILED, "The Roku TV would not list its apps, so " + app.label
                    + " could not be found on it.");
        String id = installed == null ? app.roku : app.pick(installed, app.roku);
        if (id == null || !App.safeId(id))
            throw new TvException(TvException.Kind.FAILED, app.missingOn(tv));
        // A Roku TV in standby still answers; bring the screen on first. Limited mode refuses the key, and the app opens anyway.
        String power = learnQuietly();
        if (power != null && !"PowerOn".equals(power)) {
            try { keypress("PowerOn"); } catch (TvException refused) { if (refused.kind == TvException.Kind.UNREACHABLE) throw refused; }
        }
        int code;
        try {
            code = Http.post(net, tv.address, tv.rokuPort(), "/launch/" + id, TIMEOUT, REPLY_TIMEOUT, 65536).status;
        } catch (IOException error) {
            answered = false;
            throw new TvException(TvException.Kind.UNREACHABLE, "The Roku TV is not answering. Check that it is on and on the same "
                    + "Wi-Fi as this phone.", error);
        }
        if (code == 401 || code == 403) throw new TvException(TvException.Kind.ROKU_LIMITED, LIMITED);
        if (code == 404) throw new TvException(TvException.Kind.FAILED, app.missingOn(tv));
        if (code < 200 || code >= 300) throw new TvException(TvException.Kind.FAILED, "The Roku TV did not open " + app.label + " (" + code + ").");
        return "Opening " + app.label + " on " + tv.name + ".";
    }

    @Override public void backspace() throws TvException { keypress("Backspace"); }

    @Override public void enter() throws TvException { keypress("Enter"); }

    @Override public String power() throws TvException {
        Map<String, String> info;
        try {
            info = deviceInfo(TIMEOUT);
        } catch (TvException unreachable) {
            if (unreachable.kind != TvException.Kind.UNREACHABLE) throw unreachable;
            if (!WakeOnLan.send(net, tv.macs(), tv.address))
                throw new TvException(TvException.Kind.UNREACHABLE, "The Roku TV is not answering, and this phone has not yet "
                        + "learned how to wake it. Turn it on with its own remote once; after that the phone can wake it.");
            if (events != null) events.working(tv, "Turning the Roku TV on…");
            // A Roku TV in deep standby takes about ten seconds to wake on its network; a lost packet is sent again.
            long deadline = System.currentTimeMillis() + 15000;
            while (true) {
                try {
                    info = deviceInfo(1500);
                    break;
                } catch (TvException stillAsleep) {
                    WakeOnLan.send(net, tv.macs(), tv.address);
                    if (System.currentTimeMillis() > deadline)
                        throw new TvException(TvException.Kind.UNREACHABLE, "Sent a wake-up to the Roku TV, but it has not "
                                + "answered yet. If it stays off, turn it on with its own remote.");
                    try { Thread.sleep(1000); } catch (InterruptedException stop) { Thread.currentThread().interrupt(); throw stillAsleep; }
                }
            }
        }
        learn(info);
        String mode = info.get("power-mode");
        if (mode == null || "PowerOn".equals(mode)) {
            keypress("PowerOff");
            return "Turning the Roku TV off.";
        }
        keypress("PowerOn");
        return "Turning the Roku TV on.";
    }

    @Override public void keepAlive() {}

    @Override public void disconnect() { answered = false; }
}
