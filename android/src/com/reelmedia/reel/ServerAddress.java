package com.reelmedia.reel;

import java.net.URI;
import java.net.InetAddress;
import java.util.Locale;

/** Restricts HTTP to private addresses; HTTPS always uses platform trust. */
public final class ServerAddress {
    public static String normalize(String input) {
        try {
            String value=input.trim();
            if (!value.contains("://")) value="http://"+value;
            URI uri=new URI(value);
            String scheme=uri.getScheme().toLowerCase(Locale.ROOT);
            String host=uri.getHost();
            if (!(scheme.equals("http") || scheme.equals("https")) || host==null || uri.getUserInfo()!=null || uri.getQuery()!=null || uri.getFragment()!=null)
                throw new Exception();
            if (uri.getRawPath()!=null && !uri.getRawPath().isEmpty() && !uri.getRawPath().equals("/")) throw new Exception();
            host=host.toLowerCase(Locale.ROOT);
            if (scheme.equals("http") && !isPrivateLiteral(host) && !host.matches("[a-z0-9-]+(?:\\.[a-z0-9-]+)*\\.nord")) throw new Exception();
            int port=uri.getPort();
            if (port==-1) port=scheme.equals("http")?8097:443;
            if (port<1 || port>65535) throw new Exception();
            return new URI(scheme,null,host,port,null,null,null).toASCIIString();
        } catch (Exception error) {
            throw new IllegalArgumentException("Enter your Reel server’s private Wi-Fi or mesh VPN address. Public servers require HTTPS. Do not include a path or password.");
        }
    }
    public static boolean isPrivateLiteral(String host) {
        if (!host.matches("[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+")) return false;
        String[] parts=host.split("\\."); int[] n=new int[4];
        for (int i=0;i<4;i++) {
            try { n[i]=Integer.parseInt(parts[i]); } catch(Exception e) { return false; }
            if (n[i]>255 || !Integer.toString(n[i]).equals(parts[i])) return false;
        }
        return n[0]==10 || (n[0]==172 && n[1]>=16 && n[1]<=31) || (n[0]==192 && n[1]==168) || (n[0]==100 && n[1]>=64 && n[1]<=127);
    }
    public static void verifyResolution(String base) throws Exception {
        URI uri=new URI(base);
        if (uri.getScheme().equals("http")) {
            InetAddress[] addresses=InetAddress.getAllByName(uri.getHost());
            if (addresses.length==0) throw new IllegalArgumentException("Server name did not resolve.");
            for (InetAddress address:addresses) if (!isPrivateLiteral(address.getHostAddress()))
                throw new IllegalArgumentException("This server name resolves outside a private network. Use the Reel computer's Wi-Fi or mesh VPN IPv4 address.");
        }
    }
    public static boolean sameOrigin(String base,String target) {
        try {
            URI a=new URI(base),b=new URI(target);
            int p=b.getPort()==-1?(b.getScheme().equalsIgnoreCase("https")?443:80):b.getPort();
            return a.getScheme().equalsIgnoreCase(b.getScheme()) && a.getHost().equalsIgnoreCase(b.getHost()) && a.getPort()==p && b.getUserInfo()==null;
        } catch(Exception error) { return false; }
    }
    private ServerAddress() {}
}
