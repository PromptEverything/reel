package com.reelmedia.reel.remote;

import java.io.IOException;
import java.net.DatagramSocket;
import java.net.InetSocketAddress;
import java.net.Socket;

/**
 * How the remote reaches the TVs. On a phone this is pinned to the Wi-Fi network, so a VPN
 * cannot pull the TV traffic away from the home network; elsewhere it is
 * the default network.
 */
public interface RemoteNet {
    /** A TCP connection to a TV, already connected. */
    Socket tcp(String address, int port, int timeoutMillis) throws IOException;

    /** An unbound UDP socket for discovery and wake-up packets. */
    DatagramSocket udp() throws IOException;

    /** Called around a search so the phone hears multicast replies; no-op off Android. */
    void discoveryStarted();

    void discoveryFinished();

    /** One way to reach a TV: a connected socket over one network. */
    interface Route {
        Socket connect() throws IOException;
    }

    /**
     * The Wi-Fi route first, then the default route. A TV that refuses or stays silent answers the same
     * on any route, so that is final. The phone stopping the Wi-Fi route itself (a VPN that forbids
     * leaving it reports EPERM or EACCES, which Android also throws as a ConnectException) is not: then
     * the default route is tried, and if that fails too, the block travels with its error so the reason
     * the app shows names it.
     */
    static Socket preferring(Route wifi, Route fallback) throws IOException {
        Throwable blocked = null;
        if (wifi != null) {
            try {
                return wifi.connect();
            } catch (java.net.SocketTimeoutException silent) {
                throw silent;
            } catch (java.net.ConnectException refused) {
                if (!blockedByPhone(refused)) throw refused;
                blocked = refused;
            } catch (IOException | RuntimeException notAllowed) {
                blocked = notAllowed;
            }
        }
        try {
            return fallback.connect();
        } catch (IOException | RuntimeException error) {
            if (blocked != null) error.addSuppressed(blocked);
            throw error;
        }
    }

    /** True when the phone, not the TV, stopped a connection: a VPN or firewall on the phone, or no route out. */
    static boolean blockedByPhone(Throwable error) {
        if (!(error instanceof IOException) || error.getMessage() == null) return false;
        String message = error.getMessage().toUpperCase(java.util.Locale.ROOT);
        for (String sign : new String[] {"EPERM", "EACCES", "ENETUNREACH", "OPERATION NOT PERMITTED", "PERMISSION DENIED",
                "NETWORK IS UNREACHABLE"})
            if (message.contains(sign)) return true;
        return false;
    }

    RemoteNet DIRECT = new RemoteNet() {
        @Override public Socket tcp(String address, int port, int timeoutMillis) throws IOException {
            Socket socket = new Socket();
            try {
                socket.connect(new InetSocketAddress(address, port), timeoutMillis);
                socket.setTcpNoDelay(true);
                return socket;
            } catch (IOException | RuntimeException error) {
                socket.close();
                throw error;
            }
        }

        @Override public DatagramSocket udp() throws IOException { return new DatagramSocket(); }

        @Override public void discoveryStarted() {}

        @Override public void discoveryFinished() {}
    };
}
