import com.reelmedia.reel.tv.TvAddress;
public class TvAddressTest {
    static int count=0;
    static void yes(boolean value){if(!value)throw new AssertionError("Case "+count);count++;}
    public static void main(String[] args){
        yes(TvAddress.normalize("10.23.45.20").equals("http://10.23.45.20:8098"));
        yes(TvAddress.normalize(" http://10.23.45.20:8098/tv/ ").equals("http://10.23.45.20:8098"));
        yes(TvAddress.normalize("http://192.168.123.2:8098/").equals("http://192.168.123.2:8098"));
        yes(TvAddress.normalize("172.24.23.2:9000").equals("http://172.24.23.2:9000"));
        yes(TvAddress.normalize("https://media.example.invalid").equals("https://media.example.invalid:443"));
        for(String s:new String[]{"","   ","http://example.invalid","http://203.0.113.19:8098","http://100.64.0.5:8098","javascript:alert(1)","file:///etc/passwd","http://sample@10.23.45.20","http://10.23.45.20/?token=bad","http://10.23.45.20/other","http://010.0.0.1","http://10.23.45.20:99999","http://127.0.0.1","http://10.23.45.20/#bad","http://10.23.45.20.example.invalid"}){try{TvAddress.normalize(s);throw new AssertionError(s);}catch(IllegalArgumentException expected){count++;}}
        yes(TvAddress.sameOrigin("http://10.23.45.20:8098","http://10.23.45.20:8098/tv/app.js"));
        yes(!TvAddress.sameOrigin("http://10.23.45.20:8098","http://10.23.45.20:8097/api/me"));
        yes(!TvAddress.sameOrigin("http://10.23.45.20:8098","http://10.23.45.20/api/me"));
        yes(!TvAddress.sameOrigin("http://10.23.45.20:8098","https://evil.example.invalid"));
        yes(!TvAddress.sameOrigin("http://10.23.45.20:8098","file:///tmp/foo"));
        yes(!TvAddress.sameOrigin("http://10.23.45.20:8098","blob:http://10.23.45.20:8098/abc"));
        yes(TvAddress.sameOrigin("https://media.example.invalid:443","https://media.example.invalid/tv/"));
        yes(TvAddress.isTvPage("/tv/") && TvAddress.isTvPage("/") && TvAddress.isTvPage("/tv/index.html") && !TvAddress.isTvPage("/tv/app.js"));
        String page="<head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Reel</title>";
        yes(TvAddress.tvViewport(page).equals("<head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=1280\"><title>Reel</title>"));
        yes(TvAddress.tvViewport("<p>no viewport</p>").equals("<p>no viewport</p>"));
        System.out.println("Google TV address checks: "+count+" passed.");
    }
}
