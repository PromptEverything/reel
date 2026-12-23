import com.reelmedia.reel.BuildInfo;
import com.reelmedia.reel.ServerAddress;
public class AddressTest {
    static int count=0;
    static void yes(boolean value){if(!value)throw new AssertionError("Case "+count);count++;}
    public static void main(String[] args){
        yes(ServerAddress.normalize("100.64.0.5").equals("http://100.64.0.5:8097"));
        yes(ServerAddress.normalize("http://192.168.123.2:8097/").equals("http://192.168.123.2:8097"));
        yes(ServerAddress.normalize("10.23.45.20").equals("http://10.23.45.20:8097"));
        // A configured server must pass the same checks as a manually entered address.
        yes(BuildInfo.DEFAULT_SERVER.isEmpty() || ServerAddress.normalize(BuildInfo.DEFAULT_SERVER).equals(BuildInfo.DEFAULT_SERVER));
        yes(ServerAddress.normalize("example.nord").equals("http://example.nord:8097"));
        yes(ServerAddress.normalize("https://media.example.invalid").equals("https://media.example.invalid:443"));
        for(String s:new String[]{"http://example.invalid","http://203.0.113.19:8097","javascript:alert(1)","file:///etc/passwd","http://sample@100.64.0.7","http://100.64.0.7/?token=bad","http://100.64.0.7/other","http://100.128.0.17","http://010.0.0.1","http://100.64.0.7:99999","http://server.nord.example.invalid","http://127.0.0.1","http://100.64.0.7/#bad"}){try{ServerAddress.normalize(s);throw new AssertionError(s);}catch(IllegalArgumentException expected){count++;}}
        yes(ServerAddress.sameOrigin("http://100.64.0.7:8097","http://100.64.0.7:8097/api/me"));
        yes(!ServerAddress.sameOrigin("http://100.64.0.7:8097","http://100.64.0.7:80/api/me"));
        yes(!ServerAddress.sameOrigin("http://100.64.0.7:8097","https://evil.example.invalid"));
        yes(!ServerAddress.sameOrigin("http://100.64.0.7:8097","file:///tmp/foo"));
        System.out.println("Android address security: "+count+" checks passed.");
    }
}
