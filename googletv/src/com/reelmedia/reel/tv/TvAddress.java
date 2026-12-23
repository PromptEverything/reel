package com.reelmedia.reel.tv;

import java.net.URI;
import java.util.Locale;

/** Reel TV companion addresses. Plain HTTP only to private IPv4 literals; HTTPS uses platform trust. */
public final class TvAddress {
    public static final int DEFAULT_PORT=8098;

    public static String normalize(String input) {
        try {
            String value=input==null?"":input.trim();
            if (value.isEmpty()) throw new Exception();
            if (!value.contains("://")) value="http://"+value;
            URI uri=new URI(value);
            String scheme=uri.getScheme().toLowerCase(Locale.ROOT);
            String host=uri.getHost();
            if (!(scheme.equals("http") || scheme.equals("https")) || host==null || uri.getUserInfo()!=null || uri.getQuery()!=null || uri.getFragment()!=null)
                throw new Exception();
            String path=uri.getRawPath();
            if (path!=null && !path.isEmpty() && !path.equals("/") && !path.equals("/tv") && !path.equals("/tv/")) throw new Exception();
            host=host.toLowerCase(Locale.ROOT);
            if (scheme.equals("http") && !isPrivateLiteral(host)) throw new Exception();
            int port=uri.getPort();
            if (port==-1) port=scheme.equals("http")?DEFAULT_PORT:443;
            if (port<1 || port>65535) throw new Exception();
            return new URI(scheme,null,host,port,null,null,null).toASCIIString();
        } catch (Exception error) {
            throw new IllegalArgumentException("Enter the Reel computer's address with the TV companion port (8098 by default).");
        }
    }

    /** Home-network IPv4 literals only: 10/8, 172.16/12 and 192.168/16. */
    public static boolean isPrivateLiteral(String host) {
        if (!host.matches("[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+")) return false;
        String[] parts=host.split("\\."); int[] n=new int[4];
        for (int i=0;i<4;i++) {
            try { n[i]=Integer.parseInt(parts[i]); } catch (Exception e) { return false; }
            if (n[i]>255 || !Integer.toString(n[i]).equals(parts[i])) return false;
        }
        return n[0]==10 || (n[0]==172 && n[1]>=16 && n[1]<=31) || (n[0]==192 && n[1]==168);
    }

    public static boolean sameOrigin(String base,String target) {
        try {
            URI a=new URI(base),b=new URI(target);
            if (b.getScheme()==null || b.getHost()==null) return false;
            int p=b.getPort()==-1?(b.getScheme().equalsIgnoreCase("https")?443:80):b.getPort();
            return a.getScheme().equalsIgnoreCase(b.getScheme()) && a.getHost().equalsIgnoreCase(b.getHost()) && a.getPort()==p && b.getUserInfo()==null;
        } catch (Exception error) { return false; }
    }

    /** The companion's TV page, whichever way its address was written. */
    public static boolean isTvPage(String path) {
        return "/".equals(path) || "/tv".equals(path) || "/tv/".equals(path) || "/tv/index.html".equals(path);
    }

    /** Lays the page out 1280 CSS pixels wide, the size the TV interface was designed and tested at. */
    public static String tvViewport(String html) {
        return html.replaceFirst("<meta name=\"viewport\" content=\"[^\"]*\">","<meta name=\"viewport\" content=\"width=1280\">");
    }

    private TvAddress() {}
}
