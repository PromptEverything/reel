package com.reelmedia.reel.remote;

/** The only addresses the remote ever contacts: private IPv4 addresses on the home network. */
public final class Lan {
    /** Tests only (set from this package, never by the app): also accept 127.x, where stand-in TVs listen. */
    static volatile boolean loopbackForTests;

    /** The canonical private IPv4 address in value (10/8, 172.16/12, 192.168/16), or null. */
    public static String address(String value) {
        if (value == null) return null;
        value = value.trim();
        if (value.length() < 7 || value.length() > 15) return null;
        String[] parts = value.split("\\.", -1);
        if (parts.length != 4) return null;
        int[] octets = new int[4];
        for (int i = 0; i < 4; i++) {
            String part = parts[i];
            if (part.isEmpty() || part.length() > 3 || (part.length() > 1 && part.charAt(0) == '0')) return null;
            for (int j = 0; j < part.length(); j++) if (part.charAt(j) < '0' || part.charAt(j) > '9') return null;
            octets[i] = Integer.parseInt(part);
            if (octets[i] > 255) return null;
        }
        boolean home = octets[0] == 10 || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31)
                || (octets[0] == 192 && octets[1] == 168) || (loopbackForTests && octets[0] == 127);
        if (!home) return null;
        // A network or broadcast address of a /24 is never a TV.
        if (octets[3] == 0 || octets[3] == 255) return null;
        return value;
    }

    /** The /24 broadcast address beside a TV's address, for wake-up packets. */
    public static String broadcastBeside(String address) {
        String checked = address(address);
        if (checked == null) return null;
        return checked.substring(0, checked.lastIndexOf('.')) + ".255";
    }

    private Lan() {}
}
