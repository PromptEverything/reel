package com.reelmedia.reel;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.util.Collections;

/**
 * This phone's own IPv4 address on the home Wi-Fi. The Reel computer allows a home
 * phone by this address, so the connect screen shows it. Mesh VPN addresses (100.64.0.0/10)
 * and mobile-data addresses are never reported.
 */
public final class PhoneAddress {
    public static String wifi(Context context) {
        try {
            ConnectivityManager manager = (ConnectivityManager) context.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (manager != null) {
                for (Network network : manager.getAllNetworks()) {
                    NetworkCapabilities capabilities = manager.getNetworkCapabilities(network);
                    if (capabilities == null || !capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                            || capabilities.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) continue;
                    LinkProperties link = manager.getLinkProperties(network);
                    if (link == null) continue;
                    for (LinkAddress address : link.getLinkAddresses()) {
                        String value = home(address.getAddress());
                        if (value != null) return value;
                    }
                }
            }
        } catch (RuntimeException ignored) {
            // Fall back to the interface list below.
        }
        try {
            for (NetworkInterface face : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!face.isUp() || face.isLoopback() || !face.getName().startsWith("wlan")) continue;
                for (InetAddress address : Collections.list(face.getInetAddresses())) {
                    String value = home(address);
                    if (value != null) return value;
                }
            }
        } catch (Exception ignored) {
            // No address to show.
        }
        return null;
    }

    static String home(InetAddress address) {
        if (!(address instanceof Inet4Address)) return null;
        String value = address.getHostAddress();
        if (!ServerAddress.isPrivateLiteral(value) || value.startsWith("100.")) return null;
        return value;
    }

    private PhoneAddress() {}
}
