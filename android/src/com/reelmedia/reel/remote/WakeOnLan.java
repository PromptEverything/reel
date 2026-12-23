package com.reelmedia.reel.remote;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.util.List;

/** Standard wake-on-LAN magic packets: six 0xFF bytes, then the hardware address sixteen times. */
public final class WakeOnLan {
    static final int[] PORTS = {9, 7};

    public static byte[] packet(String mac) {
        String[] parts = mac.split(":");
        if (parts.length != 6) throw new IllegalArgumentException("Bad hardware address.");
        byte[] hardware = new byte[6];
        for (int i = 0; i < 6; i++) hardware[i] = (byte) Integer.parseInt(parts[i], 16);
        byte[] packet = new byte[102];
        for (int i = 0; i < 6; i++) packet[i] = (byte) 0xFF;
        for (int i = 6; i < packet.length; i++) packet[i] = hardware[(i - 6) % 6];
        return packet;
    }

    /**
     * Sends to the network broadcast, the TV's /24 broadcast and the TV's own address (which the phone
     * may still know from before the TV slept), on the usual ports 9 and 7, three times. True if any packet left.
     */
    public static boolean send(RemoteNet net, List<String> macs, String tvAddress) {
        if (macs.isEmpty()) return false;
        boolean sent = false;
        String beside = Lan.broadcastBeside(tvAddress);
        try (DatagramSocket socket = net.udp()) {
            socket.setBroadcast(true);
            for (int round = 0; round < 3; round++) {
                for (String mac : macs) {
                    byte[] data = packet(mac);
                    for (String target : beside == null ? new String[]{"255.255.255.255", tvAddress} : new String[]{"255.255.255.255", beside, tvAddress}) {
                        if (target == null) continue;
                        for (int port : PORTS) {
                            try {
                                socket.send(new DatagramPacket(data, data.length, InetAddress.getByName(target), port));
                                sent = true;
                            } catch (IOException ignored) {
                                // Try the other targets.
                            }
                        }
                    }
                }
                try { Thread.sleep(100); } catch (InterruptedException stop) { Thread.currentThread().interrupt(); break; }
            }
        } catch (IOException | RuntimeException ignored) {
            // No network to send on.
        }
        return sent;
    }

    private WakeOnLan() {}
}
