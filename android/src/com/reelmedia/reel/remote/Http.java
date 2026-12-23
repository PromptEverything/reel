package com.reelmedia.reel.remote;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

/**
 * The little HTTP/1.1 the TVs need (Roku's control API, UPnP descriptions), sent over the same
 * connections as everything else. Android's own HTTP stack follows a proxy set on the Wi-Fi and has
 * no way back when the phone refuses the Wi-Fi route (an always-on VPN), so a Roku could fail where
 * an LG, reached over plain connections, worked.
 */
final class Http {
    static final class Reply {
        final int status;
        final String body;

        Reply(int status, String body) {
            this.status = status;
            this.body = body;
        }
    }

    /** The TV took the connection, then did not answer in time or hung up: worth one more try. */
    static final class NoReply extends IOException {
        private static final long serialVersionUID = 1L;

        NoReply(IOException cause) {
            super("The TV took the connection but did not answer.", cause);
        }
    }

    static Reply get(RemoteNet net, String address, int port, String path, int connectMillis, int replyMillis, int maxBody)
            throws IOException {
        return exchange(net, address, port, "GET", path, connectMillis, replyMillis, maxBody);
    }

    /** A POST with an empty body, as Roku's buttons are sent. */
    static Reply post(RemoteNet net, String address, int port, String path, int connectMillis, int replyMillis, int maxBody)
            throws IOException {
        return exchange(net, address, port, "POST", path, connectMillis, replyMillis, maxBody);
    }

    private static Reply exchange(RemoteNet net, String address, int port, String method, String path, int connectMillis,
                                  int replyMillis, int maxBody) throws IOException {
        if (path.isEmpty() || path.charAt(0) != '/') throw new IllegalArgumentException("Bad path.");
        for (int i = 0; i < path.length(); i++) {
            char c = path.charAt(i);
            if (c < 0x21 || c > 0x7E) throw new IllegalArgumentException("Bad path.");
        }
        Socket socket = net.tcp(address, port, connectMillis);
        try {
            socket.setSoTimeout(replyMillis);
            String request = method + " " + path + " HTTP/1.1\r\nHost: " + address + ":" + port + "\r\nAccept: */*\r\n"
                    + "Connection: close\r\n" + ("POST".equals(method) ? "Content-Length: 0\r\n" : "") + "\r\n";
            OutputStream out = socket.getOutputStream();
            out.write(request.getBytes(StandardCharsets.ISO_8859_1));
            out.flush();
            // A TV that trickles its answer is cut off too, not only one that goes quiet.
            InputStream in = new Deadline(new BufferedInputStream(socket.getInputStream()), System.currentTimeMillis() + 2L * replyMillis);
            String[] status;
            try {
                status = line(in).split(" ", 3);
            } catch (SocketTimeoutException | EOFException silent) {
                throw new NoReply(silent);
            }
            int code;
            try {
                if (status.length < 2 || !status[0].startsWith("HTTP/1.")) throw new NumberFormatException();
                code = Integer.parseInt(status[1]);
            } catch (NumberFormatException bad) {
                throw new IOException("Not an HTTP reply.");
            }
            long length = -1;
            boolean chunked = false;
            for (int count = 0; ; count++) {
                if (count > 100) throw new IOException("Too many headers.");
                String header = line(in);
                if (header.isEmpty()) break;
                int colon = header.indexOf(':');
                if (colon <= 0) continue;
                String name = header.substring(0, colon).trim().toLowerCase(Locale.ROOT), value = header.substring(colon + 1).trim();
                if (name.equals("content-length")) {
                    try { length = Long.parseLong(value); } catch (NumberFormatException bad) { throw new IOException("Bad reply length."); }
                } else if (name.equals("transfer-encoding") && value.toLowerCase(Locale.ROOT).contains("chunked")) {
                    chunked = true;
                }
            }
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            if (code < 200 || code == 204 || code == 304) {
                // No body.
            } else if (chunked) {
                while (true) {
                    String size = line(in);
                    int semicolon = size.indexOf(';');
                    long n;
                    try { n = Long.parseLong((semicolon < 0 ? size : size.substring(0, semicolon)).trim(), 16); } catch (NumberFormatException bad) {
                        throw new IOException("Bad reply chunk.");
                    }
                    if (n == 0) break;
                    copy(in, body, n, maxBody);
                    line(in);
                }
            } else if (length >= 0) {
                copy(in, body, length, maxBody);
            } else {
                byte[] buffer = new byte[4096];
                int n;
                while ((n = in.read(buffer)) != -1) {
                    if (body.size() + n > maxBody) throw new IOException("Oversized reply.");
                    body.write(buffer, 0, n);
                }
            }
            return new Reply(code, new String(body.toByteArray(), StandardCharsets.UTF_8));
        } finally {
            try { socket.close(); } catch (IOException ignored) { /* Done with it. */ }
        }
    }

    private static String line(InputStream in) throws IOException {
        StringBuilder text = new StringBuilder();
        while (true) {
            int b = in.read();
            if (b < 0) throw new EOFException("The TV closed the connection.");
            if (b == '\n') return text.toString();
            if (b != '\r') text.append((char) b);
            if (text.length() > 8192) throw new IOException("Oversized reply header.");
        }
    }

    private static void copy(InputStream in, ByteArrayOutputStream body, long n, int maxBody) throws IOException {
        if (n < 0 || body.size() + n > maxBody) throw new IOException("Oversized reply.");
        byte[] buffer = new byte[4096];
        while (n > 0) {
            int got = in.read(buffer, 0, (int) Math.min(buffer.length, n));
            if (got < 0) throw new EOFException("The TV closed the connection.");
            body.write(buffer, 0, got);
            n -= got;
        }
    }

    private static final class Deadline extends FilterInputStream {
        private final long deadline;

        Deadline(InputStream in, long deadline) {
            super(in);
            this.deadline = deadline;
        }

        private void check() throws IOException {
            if (System.currentTimeMillis() > deadline) throw new SocketTimeoutException("The TV answered too slowly.");
        }

        @Override public int read() throws IOException { check(); return in.read(); }

        @Override public int read(byte[] b, int off, int len) throws IOException { check(); return in.read(b, off, len); }
    }

    /** A few words on why a connection failed, for the message shown when nothing answers at an address. */
    static String why(Throwable error) {
        while (error instanceof TvException && error.getCause() != null) error = error.getCause();
        String reason = reason(error);
        if (error != null && !"refused".equals(reason) && !RemoteNet.blockedByPhone(error))
            for (Throwable earlier : error.getSuppressed())
                if (RemoteNet.blockedByPhone(earlier)) return reason + ", and the Wi-Fi route " + reason(earlier);
        return reason;
    }

    private static String reason(Throwable error) {
        if (error instanceof NoReply) return "connected, but no reply";
        if (RemoteNet.blockedByPhone(error)) return "blocked by the phone (" + errno(error.getMessage()) + ")";
        if (error instanceof java.net.ConnectException) return "refused";
        if (error instanceof SocketTimeoutException) return "no answer";
        if (error instanceof java.net.NoRouteToHostException) return "no route";
        if (error == null) return "no answer";
        if (error instanceof TvException) return error.getMessage();
        String message = error.getMessage();
        String text = error.getClass().getSimpleName() + (message == null ? "" : ": " + message);
        return text.length() > 80 ? text.substring(0, 80) : text;
    }

    /** "EACCES" from Android's "...: connect failed: EACCES (Permission denied)"; otherwise the last part. */
    private static String errno(String message) {
        java.util.regex.Matcher code = java.util.regex.Pattern.compile("\\bE[A-Z]{3,}\\b").matcher(message);
        if (code.find()) return code.group();
        String last = message.substring(message.lastIndexOf(": ") + 1).trim();
        return last.length() > 40 ? last.substring(0, 40) : last;
    }

    private Http() {}
}
