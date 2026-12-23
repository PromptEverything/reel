package com.reelmedia.reel.remote;

import java.util.Locale;
import java.util.Map;

/**
 * A streaming app the remote can open straight on a TV. Each TV is asked which apps it has, and
 * the app is found there by its id or, failing that, by its name, so a renamed id or one this
 * phone does not know still opens the right app.
 */
public enum App {
    // Roku's developer slot ("dev") can hold any app, so find Reel by its installed title.
    REEL("Reel", null, "com.reelmedia.tv", true, "reel"),
    // Known public Roku store and webOS application IDs.
    NETFLIX("Netflix", "12", "netflix", true, "netflix"),
    YOUTUBE("YouTube", "837", "youtube.leanback.v4", true, "youtube"),
    DISNEY_PLUS("Disney+", "291097", "com.disney.disneyplus-prod", true, "disneyplus"),
    PEACOCK("Peacock", "593099", null, true, "peacock", "peacocktv"),
    PARAMOUNT_PLUS("Paramount+", "31440", null, true, "paramountplus"),
    /** Roku's own; not offered on the LG. */
    ROKU_CHANNEL("The Roku Channel", "151908", null, false, "therokuchannel", "rokuchannel");

    /** As the picker shows it. */
    public final String label;
    /** Roku channel id when known, or null to find the app by name. */
    final String roku;
    /** LG webOS app id when known, or null: found by name on the TV. */
    final String lg;
    private final boolean onLg;
    /** Names the TVs give it, normalised (see key). */
    private final String[] names;

    App(String label, String roku, String lg, boolean onLg, String... names) {
        this.label = label;
        this.roku = roku;
        this.lg = lg;
        this.onLg = onLg;
        this.names = names;
    }

    /** Whether the picker offers this app for this TV. */
    public boolean offeredOn(Tv tv) {
        return tv != null && (tv.isRoku() || onLg);
    }

    String missingOn(Tv tv) {
        String where = label + " is not on " + tv.name + ". ";
        if (this == REEL) return where + "Install the Reel TV app, then try again.";
        return where + (tv.isRoku() ? "Add it from the Roku's Streaming Store, then try again."
                : "Add it from the Apps store on the TV, then try again.");
    }

    /** Lower case, "+" read as "plus" and "&" as "and", letters and digits only: "Disney Plus" and "Disney+" agree. */
    static String key(String name) {
        if (name == null) return "";
        String spoken = name.toLowerCase(Locale.ROOT).replace("+", "plus").replace("&", "and");
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < spoken.length(); i++) {
            char c = spoken.charAt(i);
            if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')) out.append(c);
        }
        return out.toString();
    }

    boolean named(String title) {
        String k = key(title);
        for (String name : names) if (name.equals(k)) return true;
        return false;
    }

    /**
     * This app's id among a TV's installed apps (id to name), or null when it is not there. The
     * known id wins; otherwise the name must match exactly, so YouTube is never YouTube Kids.
     */
    String pick(Map<String, String> installed, String knownId) {
        if (knownId != null && installed.containsKey(knownId)) return knownId;
        for (Map.Entry<String, String> app : installed.entrySet()) if (named(app.getValue())) return app.getKey();
        return null;
    }

    /** An id safe to put in a request path: what the TVs use, and nothing that could change the request. */
    static boolean safeId(String id) {
        if (id == null || id.isEmpty() || id.length() > 128) return false;
        for (int i = 0; i < id.length(); i++) {
            char c = id.charAt(i);
            if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '-' || c == '_'))
                return false;
        }
        return true;
    }
}
