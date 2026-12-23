package com.reelmedia.reel.remote;

import java.io.IOException;
import java.net.ConnectException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Finds Roku and LG webOS TVs on the home Wi-Fi with SSDP, as their own phone apps do. */
public final class Discovery {
    static final String ROKU_ST = "roku:ecp", LG_ST = "urn:lge-com:service:webos-second-screen:1";
    /** An LG's own device description, which states its Wi-Fi and wired hardware addresses (wifiMac, wiredMac). */
    static final String LG_INFO_ST = "urn:lge:device:tv:1", LG_INFO = "lg-info";
    static final InetSocketAddress SSDP = new InetSocketAddress("239.255.255.250", 1900);

    /** One SSDP answer. */
    static final class Answer {
        final String kind, id, address, location;

        Answer(String kind, String id, String address, String location) {
            this.kind = kind;
            this.id = id;
            this.address = address;
            this.location = location;
        }
    }

    static byte[] search(String st) {
        return ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\nST: " + st + "\r\n\r\n")
                .getBytes(StandardCharsets.US_ASCII);
    }

    /** Reads an SSDP answer from address; null unless it is a Roku or LG TV on the home network. */
    static Answer parse(String text, String from) {
        String address = Lan.address(from);
        if (address == null || !text.startsWith("HTTP/1.1 200")) return null;
        Map<String, String> headers = new LinkedHashMap<String, String>();
        for (String line : text.split("\r?\n")) {
            int colon = line.indexOf(':');
            if (colon > 0) headers.put(line.substring(0, colon).trim().toLowerCase(Locale.ROOT), line.substring(colon + 1).trim());
        }
        String st = headers.containsKey("st") ? headers.get("st") : "", usn = headers.containsKey("usn") ? headers.get("usn") : "";
        String location = headers.get("location");
        String kind;
        if (st.equalsIgnoreCase(ROKU_ST) || usn.toLowerCase(Locale.ROOT).contains("roku:ecp")) kind = Tv.ROKU;
        else if (st.equalsIgnoreCase(LG_ST) || usn.contains("webos-second-screen")) kind = Tv.LG;
        else if (st.equalsIgnoreCase(LG_INFO_ST) || usn.endsWith("::" + LG_INFO_ST)) kind = LG_INFO;
        else return null;
        String unique = usn.startsWith("uuid:") ? usn.substring(5) : usn;
        int end = unique.indexOf("::");
        if (end >= 0) unique = unique.substring(0, end);
        if (Tv.ROKU.equals(kind) && unique.toLowerCase(Locale.ROOT).startsWith("roku:ecp:")) unique = unique.substring(9);
        unique = unique.replaceAll("[^A-Za-z0-9._-]", "");
        if (unique.length() > 80) unique = unique.substring(0, 80);
        return new Answer(kind, unique.isEmpty() ? null : kind + ":" + unique, address, location);
    }

    /** Asks the network for TVs for about the given time; answers from private addresses only. */
    static List<Answer> listen(RemoteNet net, InetSocketAddress target, int millis) {
        return listen(net, target, millis, ROKU_ST, LG_ST, LG_INFO_ST);
    }

    static List<Answer> listen(RemoteNet net, InetSocketAddress target, int millis, String... targets) {
        Map<String, Answer> found = new LinkedHashMap<String, Answer>();
        net.discoveryStarted();
        try (DatagramSocket socket = net.udp()) {
            socket.setSoTimeout(200);
            long deadline = System.currentTimeMillis() + millis;
            byte[] buffer = new byte[2048];
            int round = 0;
            while (System.currentTimeMillis() < deadline) {
                // Ask three times, early: SSDP is UDP and a busy TV may miss one.
                if (round < 3 && System.currentTimeMillis() > deadline - millis + round * 400L) {
                    for (String st : targets) {
                        byte[] data = search(st);
                        try { socket.send(new DatagramPacket(data, data.length, target)); } catch (IOException ignored) { /* Retried. */ }
                    }
                    round++;
                }
                DatagramPacket packet = new DatagramPacket(buffer, buffer.length);
                try {
                    socket.receive(packet);
                } catch (SocketTimeoutException quiet) {
                    continue;
                }
                InetAddress from = packet.getAddress();
                Answer answer = parse(new String(packet.getData(), 0, packet.getLength(), StandardCharsets.ISO_8859_1),
                        from == null ? null : from.getHostAddress());
                if (answer != null) found.put(answer.kind + "@" + answer.address, answer);
            }
        } catch (IOException ignored) {
            // No network: nothing found.
        } finally {
            net.discoveryFinished();
        }
        return new ArrayList<Answer>(found.values());
    }

    /** The TVs on the home network, named and with their hardware addresses where they say. */
    public static List<Tv> find(RemoteNet net, int millis) {
        return describe(net, listen(net, SSDP, millis));
    }

    static List<Tv> describe(RemoteNet net, List<Answer> answers) {
        Map<String, String> info = new HashMap<String, String>();
        for (Answer answer : answers) if (LG_INFO.equals(answer.kind)) info.put(answer.address, answer.location);
        List<Tv> out = new ArrayList<Tv>();
        for (Answer answer : answers) {
            if (LG_INFO.equals(answer.kind)) continue;
            Tv tv = new Tv(answer.kind, answer.id, null, answer.address);
            if (tv.isRoku()) {
                tv.port = advertisedPort(answer);
                describeRoku(net, tv);
            } else {
                describeLg(net, tv, answer.location);
                for (String mac : lgMacs(net, tv.address, info.get(tv.address))) tv.addMac(mac);
            }
            out.add(tv);
        }
        return out;
    }

    /** Learns an LG's hardware addresses from its device description; true if any were new. */
    static boolean learnLgMacs(RemoteNet net, Tv tv, InetSocketAddress target, int millis) {
        boolean changed = false;
        for (Answer answer : listen(net, target, millis, LG_INFO_ST))
            if (LG_INFO.equals(answer.kind) && tv.address.equals(answer.address))
                for (String mac : lgMacs(net, tv.address, answer.location)) changed |= tv.addMac(mac);
        return changed;
    }

    private static final Pattern LG_MAC = Pattern.compile("<(?:[A-Za-z0-9]+:)?(wifiMac|wiredMac)>\\s*([0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5})\\s*</");

    /** The wifiMac and wiredMac an LG states in its description, read only from the TV itself. */
    static List<String> lgMacs(RemoteNet net, String address, String location) {
        return macsInDescription(description(net, address, location));
    }

    static List<String> macsInDescription(String xml) {
        List<String> out = new ArrayList<String>();
        if (xml == null) return out;
        Matcher m = LG_MAC.matcher(xml);
        while (m.find()) out.add(m.group(2));
        return out;
    }

    /** A UPnP description, but only one served by the TV at this address; null otherwise. */
    private static String description(RemoteNet net, String address, String location) {
        if (location == null) return null;
        try {
            URL url = new URL(location);
            if (!"http".equals(url.getProtocol()) || !address.equals(url.getHost())) return null;
            Http.Reply reply = Http.get(net, address, url.getPort() < 0 ? 80 : url.getPort(), url.getFile().isEmpty() ? "/" : url.getFile(),
                    1500, 3000, 64 * 1024);
            return reply.status == 200 ? reply.body : null;
        } catch (IOException | RuntimeException unreadable) {
            return null;
        }
    }

    /** The control port a Roku advertises for itself (8060 on every Roku), else 0 for the standard one. */
    static int advertisedPort(Answer answer) {
        try {
            URL url = new URL(answer.location);
            int port = url.getPort();
            return "http".equals(url.getProtocol()) && answer.address.equals(url.getHost()) && port > 0 && port < 65536 ? port : 0;
        } catch (IOException | RuntimeException none) {
            return 0;
        }
    }

    private static final Controller.Events QUIET = new Controller.Events() {
        @Override public void waitingForAllow(Tv tv) {}

        @Override public void tvChanged(Tv tv) {}
    };

    private static boolean describeRoku(RemoteNet net, Tv tv) {
        return rokuProblem(net, tv) == null;
    }

    /** Null if a Roku answers at the TV's address; otherwise a few words on why not. */
    private static String rokuProblem(RemoteNet net, Tv tv) {
        try {
            new RokuController(tv, net, QUIET).connect();
            return null;
        } catch (TvException unknown) {
            return Http.why(unknown);
        }
    }

    private static final Pattern FRIENDLY = Pattern.compile("<friendlyName>([^<]{1,120})</friendlyName>"),
            MODEL = Pattern.compile("<modelName>([^<]{1,80})</modelName>");

    /** Name an LG from its UPnP description, but only one served by the TV itself. */
    private static void describeLg(RemoteNet net, Tv tv, String location) {
        String xml = description(net, tv.address, location);
        if (xml == null) return;  // Unnamed is fine.
        Matcher name = FRIENDLY.matcher(xml), model = MODEL.matcher(xml);
        if (model.find()) tv.model = model.group(1).trim();
        if (name.find()) {
            String friendly = name.group(1).replace("&amp;", "&").trim();
            if (friendly.startsWith("[LG]")) friendly = friendly.substring(4).trim();
            if (!friendly.isEmpty()) tv.name = friendly;
        }
    }

    /**
     * What answers at an address typed in by hand: a Roku (its control API answers) and/or an LG
     * (a WebSocket opens on its control port; no pairing is asked for here).
     */
    public static List<Tv> at(RemoteNet net, String typed, int rokuPort, int lgSecurePort, int lgPlainPort) throws TvException {
        String address = Lan.address(typed);
        if (address == null) throw new TvException(TvException.Kind.FAILED, "Type the TV's private IPv4 address.");
        List<Tv> out = new ArrayList<Tv>();
        List<String> why = new ArrayList<String>();
        Tv roku = new Tv(Tv.ROKU, null, null, address);
        roku.port = rokuPort;
        String rokuProblem = rokuProblem(net, roku);
        if (rokuProblem == null) out.add(roku);
        else why.add("Roku: " + rokuProblem);
        Tv lg = new Tv(Tv.LG, null, null, address);
        lg.securePort = lgSecurePort;
        lg.plainPort = lgPlainPort;
        IOException lgProblem = null;
        for (int[] port : new int[][]{{lg.lgSecurePort(), 1}, {lg.lgPlainPort(), 0}}) {
            try {
                WebSocket.open(net, address, port[0], port[1] == 1, "/", 2000, 65536).close();
                out.add(lg);
                lgProblem = null;
                break;
            } catch (ConnectException refused) {
                lgProblem = refused;  // Try the other port.
            } catch (IOException silent) {
                lgProblem = silent;
                if (silent instanceof SocketTimeoutException) break;
            }
        }
        if (lgProblem != null) why.add("LG: " + Http.why(lgProblem));
        // Why each kind of TV did not answer, so a report says whether the TV refused or the phone did.
        if (out.isEmpty()) throw new TvException(TvException.Kind.UNREACHABLE, "No Roku or LG TV answered at " + address
                + ". Check the address and that the TV is on. (" + join(why) + ")");
        return out;
    }

    private static String join(List<String> parts) {
        StringBuilder out = new StringBuilder();
        for (String part : parts) out.append(out.length() == 0 ? "" : "; ").append(part);
        return out.toString();
    }

    private Discovery() {}
}
