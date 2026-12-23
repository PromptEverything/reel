package com.reelmedia.reel.remote;

import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import java.util.Base64;
import java.util.Locale;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * A small RFC 6455 client: text messages, ping and pong, close. No extensions.
 * TVs present self-signed certificates, so a TLS connection trusts the address (a private
 * home-network address, checked by Lan) rather than a certificate, as Reel's server does.
 */
final class WebSocket implements Closeable {
    interface Listener {
        void message(String text);

        void closed(IOException why);
    }

    private static final String GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
    private static final SecureRandom RANDOM = new SecureRandom();
    private final Socket socket;
    private final InputStream in;
    private final OutputStream out;
    private final int maxMessage;
    private volatile boolean closed;

    private WebSocket(Socket socket, InputStream in, int maxMessage) throws IOException {
        this.socket = socket;
        this.in = in;
        this.out = socket.getOutputStream();
        this.maxMessage = maxMessage;
    }

    static WebSocket open(RemoteNet net, String address, int port, boolean secure, String path, int timeoutMillis,
                          int maxMessage) throws IOException {
        Socket raw = net.tcp(address, port, timeoutMillis);
        Socket socket = raw;
        try {
            raw.setSoTimeout(timeoutMillis);
            if (secure) {
                SSLSocket tls = (SSLSocket) trustAddress().getSocketFactory().createSocket(raw, address, port, true);
                tls.setSoTimeout(timeoutMillis);
                tls.startHandshake();
                socket = tls;
            }
            byte[] nonce = new byte[16];
            RANDOM.nextBytes(nonce);
            String key = Base64.getEncoder().encodeToString(nonce);
            String request = "GET " + path + " HTTP/1.1\r\nHost: " + address + ":" + port + "\r\nUpgrade: websocket\r\n"
                    + "Connection: Upgrade\r\nSec-WebSocket-Key: " + key + "\r\nSec-WebSocket-Version: 13\r\n\r\n";
            socket.getOutputStream().write(request.getBytes(StandardCharsets.ISO_8859_1));
            socket.getOutputStream().flush();
            InputStream in = socket.getInputStream();
            String head = readHead(in);
            String[] lines = head.split("\r\n");
            String[] status = lines[0].split(" ");
            String accept = null;
            for (int i = 1; i < lines.length; i++) {
                int colon = lines[i].indexOf(':');
                if (colon > 0 && lines[i].substring(0, colon).trim().toLowerCase(Locale.ROOT).equals("sec-websocket-accept"))
                    accept = lines[i].substring(colon + 1).trim();
            }
            String expected = Base64.getEncoder().encodeToString(
                    MessageDigest.getInstance("SHA-1").digest((key + GUID).getBytes(StandardCharsets.ISO_8859_1)));
            if (status.length < 2 || !"101".equals(status[1]) || !expected.equals(accept))
                throw new IOException("The TV refused the connection.");
            socket.setSoTimeout(0);
            return new WebSocket(socket, in, maxMessage);
        } catch (IOException error) {
            closeQuietly(socket);
            closeQuietly(raw);
            throw error;
        } catch (Exception error) {
            closeQuietly(socket);
            closeQuietly(raw);
            throw new IOException("The TV connection could not be set up.", error);
        }
    }

    private static SSLContext trustAddress() throws Exception {
        TrustManager trustAll = new X509TrustManager() {
            @Override public void checkClientTrusted(X509Certificate[] chain, String type) {}

            @Override public void checkServerTrusted(X509Certificate[] chain, String type) {}

            @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        };
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, new TrustManager[]{trustAll}, RANDOM);
        return context;
    }

    private static String readHead(InputStream in) throws IOException {
        ByteArrayOutputStream head = new ByteArrayOutputStream();
        int matched = 0;
        while (matched < 4) {
            int b = in.read();
            if (b < 0) throw new EOFException("The TV closed the connection.");
            head.write(b);
            if (head.size() > 16384) throw new IOException("The TV sent an oversized reply.");
            matched = (b == '\r' && (matched == 0 || matched == 2)) || (b == '\n' && (matched == 1 || matched == 3)) ? matched + 1
                    : b == '\r' ? 1 : 0;
        }
        return new String(head.toByteArray(), StandardCharsets.ISO_8859_1);
    }

    /** Reads on a daemon thread until the connection ends, answering pings. */
    void start(final Listener listener, String name) {
        Thread reader = new Thread(new Runnable() {
            @Override public void run() {
                IOException why = null;
                try {
                    while (!closed) {
                        String text = next();
                        if (text == null) break;
                        listener.message(text);
                    }
                } catch (IOException error) {
                    why = error;
                } catch (RuntimeException error) {
                    why = new IOException("Unexpected reply from the TV.", error);
                } finally {
                    boolean wasOpen = !closed;
                    close();
                    if (wasOpen) listener.closed(why == null ? new EOFException("The TV closed the connection.") : why);
                }
            }
        }, name);
        reader.setDaemon(true);
        reader.start();
    }

    /** The next text message, or null once the TV closes the connection. */
    private String next() throws IOException {
        ByteArrayOutputStream message = new ByteArrayOutputStream();
        boolean inMessage = false;
        while (true) {
            int first = readByte(), second = readByte();
            int opcode = first & 0x0F;
            long size = second & 0x7F;
            if (size == 126) size = ((long) readByte() << 8) | readByte();
            else if (size == 127) {
                size = 0;
                for (int i = 0; i < 8; i++) size = (size << 8) | readByte();
            }
            if (size < 0 || size > maxMessage || message.size() + size > maxMessage)
                throw new IOException("The TV sent an oversized message.");
            byte[] mask = (second & 0x80) != 0 ? readFully(4) : null;
            byte[] payload = readFully((int) size);
            if (mask != null) for (int i = 0; i < payload.length; i++) payload[i] ^= mask[i % 4];
            if (opcode == 0x9) { frame(0xA, payload); continue; }
            if (opcode == 0xA) continue;
            if (opcode == 0x8) {
                try { frame(0x8, new byte[0]); } catch (IOException ignored) { /* Closing anyway. */ }
                return null;
            }
            if (opcode == 0x1 || opcode == 0x2) {
                if (inMessage) throw new IOException("The TV interleaved messages.");
                inMessage = true;
            } else if (opcode != 0x0 || !inMessage) throw new IOException("The TV sent an unknown frame.");
            message.write(payload, 0, payload.length);
            if ((first & 0x80) != 0) return new String(message.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private int readByte() throws IOException {
        int b = in.read();
        if (b < 0) throw new EOFException("The TV closed the connection.");
        return b;
    }

    private byte[] readFully(int size) throws IOException {
        byte[] data = new byte[size];
        int at = 0;
        while (at < size) {
            int n = in.read(data, at, size - at);
            if (n < 0) throw new EOFException("The TV closed the connection.");
            at += n;
        }
        return data;
    }

    void send(String text) throws IOException {
        frame(0x1, text.getBytes(StandardCharsets.UTF_8));
    }

    void ping() throws IOException {
        frame(0x9, new byte[0]);
    }

    private synchronized void frame(int opcode, byte[] payload) throws IOException {
        if (closed && opcode != 0x8) throw new IOException("The TV connection is closed.");
        ByteArrayOutputStream frame = new ByteArrayOutputStream(payload.length + 14);
        frame.write(0x80 | opcode);
        int size = payload.length;
        if (size < 126) frame.write(0x80 | size);
        else if (size < 65536) {
            frame.write(0x80 | 126);
            frame.write(size >> 8);
            frame.write(size);
        } else {
            frame.write(0x80 | 127);
            for (int i = 7; i >= 0; i--) frame.write((int) ((long) size >> (8 * i)));
        }
        byte[] mask = new byte[4];
        RANDOM.nextBytes(mask);
        frame.write(mask, 0, 4);
        for (int i = 0; i < size; i++) frame.write(payload[i] ^ mask[i % 4]);
        out.write(frame.toByteArray());
        out.flush();
    }

    boolean isOpen() { return !closed; }

    @Override public void close() {
        if (closed) return;
        closed = true;
        // Saying goodbye (the close frame, then TLS's own) is network traffic, which Android forbids on the
        // screen's thread, and close() is called from there: it happens on a short thread of its own.
        Thread goodbye = new Thread(new Runnable() {
            @Override public void run() {
                try { frame(0x8, new byte[]{0x03, (byte) 0xE8}); } catch (IOException ignored) { /* Already gone. */ }
                closeQuietly(socket);
            }
        }, "reel-websocket-close");
        goodbye.setDaemon(true);
        goodbye.start();
    }

    private static void closeQuietly(Socket socket) {
        try { socket.close(); } catch (IOException ignored) { /* Nothing to do. */ }
    }
}
