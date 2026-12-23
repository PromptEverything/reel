package com.reelmedia.reel.remote;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The little JSON the TV protocols need: objects, arrays, strings, numbers, booleans, null.
 * Plain Java so the remote runs (and is tested) off Android too; org.json exists only on Android.
 */
public final class Json {
    private static final int MAX_DEPTH = 64;
    private final String text;
    private int at;

    private Json(String text) { this.text = text; }

    /** Parse one JSON value; IllegalArgumentException if text is not exactly one valid value. */
    public static Object parse(String text) {
        if (text == null) throw new IllegalArgumentException("No JSON.");
        Json parser = new Json(text);
        Object value = parser.value(0);
        parser.space();
        if (parser.at != text.length()) throw new IllegalArgumentException("Unexpected text after JSON.");
        return value;
    }

    /** The value as an object, or an empty one. */
    @SuppressWarnings("unchecked")
    public static Map<String, Object> object(Object value) {
        return value instanceof Map ? (Map<String, Object>) value : new LinkedHashMap<String, Object>();
    }

    /** The value as an array, or an empty one. */
    @SuppressWarnings("unchecked")
    public static List<Object> array(Object value) {
        return value instanceof List ? (List<Object>) value : new ArrayList<Object>();
    }

    /** A string member, or null when absent or not a string. */
    public static String string(Map<String, Object> object, String name) {
        Object value = object.get(name);
        return value instanceof String ? (String) value : null;
    }

    public static Map<String, Object> map(Object... pairs) {
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        for (int i = 0; i + 1 < pairs.length; i += 2) out.put((String) pairs[i], pairs[i + 1]);
        return out;
    }

    public static String write(Object value) {
        StringBuilder out = new StringBuilder();
        write(out, value);
        return out.toString();
    }

    private static void write(StringBuilder out, Object value) {
        if (value == null) out.append("null");
        else if (value instanceof String) quote(out, (String) value);
        else if (value instanceof Boolean) out.append(value.toString());
        else if (value instanceof Double || value instanceof Float) {
            double number = ((Number) value).doubleValue();
            if (Double.isNaN(number) || Double.isInfinite(number)) throw new IllegalArgumentException("Not a JSON number.");
            if (number == Math.rint(number) && Math.abs(number) < 1e15) out.append((long) number);
            else out.append(number);
        } else if (value instanceof Number) out.append(((Number) value).longValue());
        else if (value instanceof Map) {
            out.append('{');
            boolean first = true;
            for (Object entry : ((Map<?, ?>) value).entrySet()) {
                Map.Entry<?, ?> pair = (Map.Entry<?, ?>) entry;
                if (!first) out.append(',');
                first = false;
                quote(out, String.valueOf(pair.getKey()));
                out.append(':');
                write(out, pair.getValue());
            }
            out.append('}');
        } else if (value instanceof Iterable) {
            out.append('[');
            Iterator<?> items = ((Iterable<?>) value).iterator();
            while (items.hasNext()) {
                write(out, items.next());
                if (items.hasNext()) out.append(',');
            }
            out.append(']');
        } else throw new IllegalArgumentException("Cannot write " + value.getClass().getSimpleName() + " as JSON.");
    }

    private static void quote(StringBuilder out, String value) {
        out.append('"');
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            switch (c) {
                case '"': out.append("\\\""); break;
                case '\\': out.append("\\\\"); break;
                case '\n': out.append("\\n"); break;
                case '\r': out.append("\\r"); break;
                case '\t': out.append("\\t"); break;
                default:
                    if (c < 0x20 || c == 0x2028 || c == 0x2029) out.append(String.format("\\u%04x", (int) c));
                    else out.append(c);
            }
        }
        out.append('"');
    }

    private void space() {
        while (at < text.length()) {
            char c = text.charAt(at);
            if (c != ' ' && c != '\n' && c != '\r' && c != '\t') return;
            at++;
        }
    }

    private IllegalArgumentException error(String message) {
        return new IllegalArgumentException(message + " at character " + at + ".");
    }

    private Object value(int depth) {
        if (depth > MAX_DEPTH) throw error("JSON nested too deeply");
        space();
        if (at >= text.length()) throw error("JSON ended early");
        char c = text.charAt(at);
        if (c == '{') return object(depth);
        if (c == '[') return array(depth);
        if (c == '"') return string();
        if (c == '-' || (c >= '0' && c <= '9')) return number();
        if (text.startsWith("true", at)) { at += 4; return Boolean.TRUE; }
        if (text.startsWith("false", at)) { at += 5; return Boolean.FALSE; }
        if (text.startsWith("null", at)) { at += 4; return null; }
        throw error("Unexpected JSON");
    }

    private Map<String, Object> object(int depth) {
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        at++;
        space();
        if (at < text.length() && text.charAt(at) == '}') { at++; return out; }
        while (true) {
            space();
            if (at >= text.length() || text.charAt(at) != '"') throw error("Expected a JSON name");
            String name = string();
            space();
            if (at >= text.length() || text.charAt(at) != ':') throw error("Expected ':'");
            at++;
            out.put(name, value(depth + 1));
            space();
            if (at >= text.length()) throw error("JSON object not closed");
            char c = text.charAt(at++);
            if (c == '}') return out;
            if (c != ',') throw error("Expected ',' or '}'");
        }
    }

    private List<Object> array(int depth) {
        List<Object> out = new ArrayList<Object>();
        at++;
        space();
        if (at < text.length() && text.charAt(at) == ']') { at++; return out; }
        while (true) {
            out.add(value(depth + 1));
            space();
            if (at >= text.length()) throw error("JSON array not closed");
            char c = text.charAt(at++);
            if (c == ']') return out;
            if (c != ',') throw error("Expected ',' or ']'");
        }
    }

    private String string() {
        StringBuilder out = new StringBuilder();
        at++;
        while (true) {
            if (at >= text.length()) throw error("JSON string not closed");
            char c = text.charAt(at++);
            if (c == '"') return out.toString();
            if (c < 0x20) throw error("Control character in JSON string");
            if (c != '\\') { out.append(c); continue; }
            if (at >= text.length()) throw error("JSON string not closed");
            char e = text.charAt(at++);
            switch (e) {
                case '"': out.append('"'); break;
                case '\\': out.append('\\'); break;
                case '/': out.append('/'); break;
                case 'b': out.append('\b'); break;
                case 'f': out.append('\f'); break;
                case 'n': out.append('\n'); break;
                case 'r': out.append('\r'); break;
                case 't': out.append('\t'); break;
                case 'u':
                    if (at + 4 > text.length()) throw error("Bad JSON escape");
                    try { out.append((char) Integer.parseInt(text.substring(at, at + 4), 16)); }
                    catch (NumberFormatException bad) { throw error("Bad JSON escape"); }
                    at += 4;
                    break;
                default: throw error("Bad JSON escape");
            }
        }
    }

    private Object number() {
        int start = at;
        if (text.charAt(at) == '-') at++;
        boolean fraction = false;
        while (at < text.length()) {
            char c = text.charAt(at);
            if (c >= '0' && c <= '9') at++;
            else if (c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') { fraction = true; at++; }
            else break;
        }
        String digits = text.substring(start, at);
        try {
            if (!fraction) {
                try { return Long.parseLong(digits); }
                catch (NumberFormatException tooLong) { return Double.parseDouble(digits); }
            }
            return Double.parseDouble(digits);
        } catch (NumberFormatException bad) {
            throw error("Bad JSON number");
        }
    }
}
