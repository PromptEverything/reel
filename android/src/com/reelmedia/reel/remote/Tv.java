package com.reelmedia.reel.remote;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/** A TV the phone has found or been given, as kept on the phone between uses. */
public final class Tv {
    public static final String ROKU = "roku", LG = "lg";
    private static final Pattern MAC = Pattern.compile("[0-9a-f]{2}(:[0-9a-f]{2}){5}");

    /** ROKU or LG. */
    public final String kind;
    /** Stable identity: the TV's SSDP unique name when known, else its kind and address. */
    public volatile String id;
    public volatile String name;
    public volatile String model;
    /** Its private IPv4 address on the home network. */
    public volatile String address;
    /** Hardware addresses for wake-on-LAN, lower case with colons. */
    public final List<String> macs = new ArrayList<String>();
    /** The LG's client key, given once the TV allowed this phone; null otherwise. */
    public volatile String key;
    /** Test hook: control ports other than the platforms' fixed ones. 0 means the standard port. */
    public int port, securePort, plainPort;

    public Tv(String kind, String id, String name, String address) {
        if (!ROKU.equals(kind) && !LG.equals(kind)) throw new IllegalArgumentException("Unknown TV kind.");
        String checked = Lan.address(address);
        if (checked == null) throw new IllegalArgumentException("Only TVs on the home network can be used.");
        this.kind = kind;
        this.id = id == null || id.isEmpty() ? kind + ":" + checked : id;
        this.name = name == null || name.trim().isEmpty() ? defaultName(kind) : name.trim();
        this.address = checked;
    }

    public static String defaultName(String kind) { return ROKU.equals(kind) ? "Roku TV" : "LG TV"; }

    public String kindLabel() { return ROKU.equals(kind) ? "Roku" : "LG"; }

    public boolean isRoku() { return ROKU.equals(kind); }

    /** Adds a hardware address if it is well formed and new; true when added. */
    public synchronized boolean addMac(String mac) {
        if (mac == null) return false;
        String clean = mac.trim().toLowerCase(java.util.Locale.ROOT).replace('-', ':');
        if (!MAC.matcher(clean).matches() || "00:00:00:00:00:00".equals(clean) || macs.contains(clean)) return false;
        macs.add(clean);
        return true;
    }

    public synchronized List<String> macs() { return new ArrayList<String>(macs); }

    Map<String, Object> toJson() {
        Map<String, Object> out = Json.map("kind", kind, "id", id, "name", name, "address", address, "macs", macs());
        if (model != null) out.put("model", model);
        if (key != null) out.put("key", key);
        return out;
    }

    static Tv fromJson(Object value) {
        Map<String, Object> data = Json.object(value);
        Tv tv = new Tv(Json.string(data, "kind"), Json.string(data, "id"), Json.string(data, "name"), Json.string(data, "address"));
        tv.model = Json.string(data, "model");
        String key = Json.string(data, "key");
        tv.key = key != null && !key.isEmpty() && key.length() <= 256 ? key : null;
        for (Object mac : Json.array(data.get("macs"))) if (mac instanceof String) tv.addMac((String) mac);
        return tv;
    }

    /** The saved list, ignoring anything unreadable so one bad entry cannot lose the rest. */
    public static List<Tv> listFromJson(String text) {
        List<Tv> out = new ArrayList<Tv>();
        if (text == null || text.isEmpty()) return out;
        Object parsed;
        try { parsed = Json.parse(text); }
        catch (IllegalArgumentException bad) { return out; }
        for (Object item : Json.array(parsed)) {
            try {
                Tv tv = fromJson(item);
                boolean duplicate = false;
                for (Tv other : out) duplicate |= other.id.equals(tv.id);
                if (!duplicate) out.add(tv);
            } catch (RuntimeException skipped) {
                // Unreadable entry.
            }
        }
        return out;
    }

    public static String listToJson(List<Tv> tvs) {
        List<Object> out = new ArrayList<Object>();
        for (Tv tv : tvs) out.add(tv.toJson());
        return Json.write(out);
    }

    int rokuPort() { return port > 0 ? port : 8060; }

    int lgSecurePort() { return securePort > 0 ? securePort : 3001; }

    int lgPlainPort() { return plainPort > 0 ? plainPort : 3000; }
}
