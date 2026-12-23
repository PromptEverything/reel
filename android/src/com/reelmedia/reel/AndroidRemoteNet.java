package com.reelmedia.reel;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.wifi.WifiManager;
import com.reelmedia.reel.remote.RemoteNet;
import java.io.IOException;
import java.net.DatagramSocket;
import java.net.InetSocketAddress;
import java.net.Socket;

/**
 * TV traffic goes out on the Wi-Fi network itself, so a VPN on the phone
 * cannot route it away from the home network. Without Wi-Fi it falls back to the default network,
 * where the TVs' private addresses simply do not answer.
 */
final class AndroidRemoteNet implements RemoteNet {
    private final ConnectivityManager connectivity;
    private final WifiManager wifi;
    private WifiManager.MulticastLock lock;

    AndroidRemoteNet(Context context) {
        connectivity = (ConnectivityManager) context.getSystemService(Context.CONNECTIVITY_SERVICE);
        wifi = (WifiManager) context.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
    }

    private Network wifiNetwork() {
        try {
            if (connectivity == null) return null;
            for (Network network : connectivity.getAllNetworks()) {
                NetworkCapabilities caps = connectivity.getNetworkCapabilities(network);
                if (caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN))
                    return network;
            }
        } catch (RuntimeException ignored) {
            // Fall back to the default network.
        }
        return null;
    }

    @Override public Socket tcp(String address, int port, int timeoutMillis) throws IOException {
        Network network = wifiNetwork();
        // A VPN that forbids leaving it stops the Wi-Fi route: then the default route is tried.
        return RemoteNet.preferring(
                network == null ? null : () -> connect(network.getSocketFactory().createSocket(), address, port, timeoutMillis),
                () -> connect(new Socket(), address, port, timeoutMillis));
    }

    private static Socket connect(Socket socket, String address, int port, int timeoutMillis) throws IOException {
        try {
            socket.connect(new InetSocketAddress(address, port), timeoutMillis);
            socket.setTcpNoDelay(true);
            return socket;
        } catch (IOException | RuntimeException error) {
            socket.close();
            throw error;
        }
    }

    @Override public DatagramSocket udp() throws IOException {
        DatagramSocket socket = new DatagramSocket();
        Network network = wifiNetwork();
        if (network != null) {
            try { network.bindSocket(socket); } catch (IOException | RuntimeException unbound) { /* Default route. */ }
        }
        return socket;
    }

    @Override public synchronized void discoveryStarted() {
        try {
            if (wifi == null) return;
            if (lock == null) {
                lock = wifi.createMulticastLock("reel-tv-search");
                lock.setReferenceCounted(false);
            }
            lock.acquire();
        } catch (RuntimeException ignored) {
            // Searching still works on most phones without it.
        }
    }

    @Override public synchronized void discoveryFinished() {
        try {
            if (lock != null && lock.isHeld()) lock.release();
        } catch (RuntimeException ignored) {
            // Already released.
        }
    }
}
