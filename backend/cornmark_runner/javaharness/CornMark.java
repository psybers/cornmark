package cornmark.harness;

import java.io.*;
import java.lang.reflect.*;
import java.math.BigInteger;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

/**
 * CornMark JVM harness helper. Two modes, both invoked by
 * {@code java_harness.py} inside the sandbox:
 *
 * <pre>
 *   CornMark index &lt;build-dir&gt;            scan compiled classes → JSON index on stdout
 *   CornMark worker                      stdin spec → invoke method → marker JSON on stdout
 * </pre>
 *
 * The index reports each top-level class's fully-qualified name, whether
 * it declares {@code public static void main(String[])}, and its method
 * names — enough for the Python side to do unique/ambiguous discovery
 * exactly like the CPython harness does over source files.
 *
 * The worker reads a JSON spec on stdin
 * ({@code build_dir, class_name, method, arguments:[literal-src,…]}),
 * parses Python-literal-syntax arguments, invokes the named static or
 * instance method (instance methods run on a fresh no-arg-constructed
 * receiver per case), and prints {@code __CORNMARK_RESULT__ {json}} on stdout.
 *
 * Deliberately self-contained: no external dependencies so it compiles
 * with plain {@code javac} at image build time.
 */
public final class CornMark {

    private CornMark() {}

    public static void main(String[] args) throws Exception {
        if (args.length == 0) {
            System.err.println("usage: CornMark index <build-dir> | CornMark worker");
            System.exit(2);
        }
        switch (args[0]) {
            case "index" -> index(Paths.get(args[1]));
            case "worker" -> worker();
            default -> {
                System.err.println("unknown mode: " + args[0]);
                System.exit(2);
            }
        }
    }

    // ------------------------------------------------------------------
    // index mode
    // ------------------------------------------------------------------

    private static void index(Path buildDir) throws Exception {
        List<Path> classes = new ArrayList<>();
        try (var stream = Files.walk(buildDir)) {
            stream.filter(p -> p.toString().endsWith(".class"))
                    // Nested classes (Outer$Inner) stay discoverable:
                    // the path→binary-name mapping keeps '$' and
                    // Class.forName accepts it.
                    .forEach(classes::add);
        }
        classes.sort(Comparator.comparing(Path::toString));
        URLClassLoader loader = new URLClassLoader(
                new URL[]{buildDir.toUri().toURL()}, CornMark.class.getClassLoader());
        StringBuilder out = new StringBuilder("{\"classes\":[");
        boolean first = true;
        for (Path cls : classes) {
            String rel = buildDir.relativize(cls).toString();
            String fqcn = rel.substring(0, rel.length() - ".class".length())
                    .replace(File.separatorChar, '.');
            Class<?> c;
            try {
                c = Class.forName(fqcn, false, loader);
            } catch (Throwable t) {
                continue; // unloadable class cannot be a target
            }
            // Anonymous, local, and non-static member classes are
            // implementation details of other classes: they can never
            // be constructed for an instance call, so indexing their
            // methods would only produce phantom ambiguous_function
            // matches (e.g. an anonymous Comparator's compare).
            if (c.isAnonymousClass() || c.isLocalClass()
                    || (c.isMemberClass() && !Modifier.isStatic(c.getModifiers()))) {
                continue;
            }
            boolean hasMain = false;
            TreeSet<String> methods = new TreeSet<>();
            for (Method m : c.getDeclaredMethods()) {
                if (m.isSynthetic() || m.isBridge()) continue;
                methods.add(m.getName());
                if (m.getName().equals("main")
                        && Modifier.isPublic(m.getModifiers())
                        && Modifier.isStatic(m.getModifiers())
                        && m.getParameterCount() == 1
                        && m.getParameterTypes()[0] == String[].class
                        && m.getReturnType() == void.class) {
                    hasMain = true;
                }
            }
            if (!first) out.append(',');
            first = false;
            out.append("{\"class\":").append(Json.quote(fqcn))
               .append(",\"main\":").append(hasMain)
               .append(",\"methods\":[");
            boolean mf = true;
            for (String name : methods) {
                if (!mf) out.append(',');
                mf = false;
                out.append(Json.quote(name));
            }
            out.append("]}");
        }
        out.append("]}");
        System.out.println(out);
    }

    // ------------------------------------------------------------------
    // worker mode
    // ------------------------------------------------------------------

    private static void worker() throws Exception {
        String stdin = new String(System.in.readAllBytes(), StandardCharsets.UTF_8);
        Map<String, Object> spec = Json.parseObject(stdin);
        String buildDir = (String) spec.get("build_dir");
        String className = (String) spec.get("class_name");
        String method = (String) spec.get("method");
        List<Object> argSpecs = (List<Object>) spec.get("arguments");
        // Per-case nonce echoed in the result marker so student code
        // cannot forge ``__CORNMARK_RESULT__`` lines — it never learns
        // the nonce (same protocol as the C/C++ and CPython workers).
        // Kept as a worker()-local: it is passed to fail/printResult by
        // parameter and never stored in a field a reflective student
        // could read back.
        Object nonceValue = spec.get("nonce");
        String nonce = nonceValue instanceof String ? (String) nonceValue : null;
        // Kotlin marks its worker specs so singleton receivers (object /
        // companion object) resolve to their INSTANCE/Companion field
        // instead of the private constructor.
        boolean kotlin = Boolean.TRUE.equals(spec.get("kotlin"));

        URLClassLoader loader = new URLClassLoader(
                new URL[]{Paths.get(buildDir).toUri().toURL()},
                CornMark.class.getClassLoader());
        try {
            Class<?> cls = Class.forName(className, true, loader);
            List<Object> args = new ArrayList<>();
            List<Method> candidates = new ArrayList<>();
            for (Method m : cls.getDeclaredMethods()) {
                if (m.isSynthetic() || m.isBridge()) continue;
                if (m.getName().equals(method)) {
                    candidates.add(m);
                }
            }
            if (candidates.isEmpty()) {
                fail("MissingFunction", "no method '" + method + "' on " + className, nonce);
                return;
            }
            // Parse literals first so a bad argument reports BadLiteral even
            // when the method itself would also fail to resolve.
            List<Object> literals = new ArrayList<>();
            try {
                for (Object src : argSpecs) literals.add(Literals.parse((String) src));
            } catch (IllegalArgumentException e) {
                fail("BadLiteral", e.getMessage(), nonce);
                return;
            }
            // Overload resolution: score every arity-compatible candidate
            // by how literally its parameters match the argument values
            // (exact type < widening reference < numeric/char coercion <
            // collection element coercion). Only candidates at the best
            // score that actually coerce are viable — a range-limited
            // coercion failure (e.g. a huge literal into int) must not
            // poison a wider viable overload, and ambiguity is judged
            // among viable signatures only.
            int bestScore = Integer.MAX_VALUE;
            List<Method> viable = new ArrayList<>();
            for (Method m : candidates) {
                if (m.getParameterCount() != literals.size()) continue;
                java.lang.reflect.Type[] ptypes = m.getGenericParameterTypes();
                int score = 0;
                boolean ok = true;
                for (int i = 0; i < ptypes.length; i++) {
                    int c = matchCost(ptypes[i], literals.get(i));
                    if (c < 0) { ok = false; break; }
                    score += c;
                }
                if (!ok || score > bestScore) continue;
                if (score < bestScore) {
                    bestScore = score;
                    viable.clear();
                }
                try {
                    coerce(ptypes, literals);
                    viable.add(m);
                } catch (IllegalArgumentException ignored) {
                    // Not callable with these arguments after all.
                }
            }
            Method chosen = null;
            Object[] coerced = null;
            if (viable.size() == 1) {
                chosen = viable.get(0);
                try {
                    coerced = coerce(
                            chosen.getGenericParameterTypes(), literals);
                } catch (IllegalArgumentException e) {
                    chosen = null;
                }
            } else if (viable.size() > 1) {
                // More than one distinct signature at the best score —
                // genuine ambiguity (same-signature duplicates cannot
                // exist, so every entry is a distinct overload).
                fail("AmbiguousFunction",
                        "ambiguous overloads for '" + method + "' on " + className, nonce);
                return;
            }
            if (chosen == null || coerced == null) {
                // The name exists but no signature accepts the arguments —
                // the student's bug, not broken authoring (mirrors Python's
                // TypeError → failed rather than MissingFunction → error).
                fail("TypeError",
                        "no compatible signature for '" + method + "' on " + className, nonce);
                return;
            }
            chosen.setAccessible(true);
            Object receiver = null;
            if (!Modifier.isStatic(chosen.getModifiers())) {
                try {
                    receiver = newInstance(cls, kotlin);
                } catch (NoSuchMethodException | InstantiationException
                        | IllegalArgumentException e) {
                    // No usable no-arg constructor: none declared
                    // (NoSuchMethod), abstract class (Instantiation), or
                    // enum (IllegalArgument). A constructor that throws
                    // is InvocationTargetException — handled below as a
                    // student error, not a signature problem.
                    fail("TypeError", "no no-arg constructor for " + className, nonce);
                    return;
                }
            }
            Object result = chosen.invoke(receiver, coerced);
            Object encoded = encode(result);
            printResult("{\"ok\":true,\"result\":" + Json.write(encoded) + "}", nonce);
        } catch (InvocationTargetException e) {
            Throwable cause = e.getCause() != null ? e.getCause() : e;
            String msg = cause.getMessage();
            printResult("{\"ok\":false,\"error\":{\"type\":" + Json.quote(
                    cause.getClass().getSimpleName())
                    + ",\"message\":" + Json.quote(msg == null ? "" : msg) + "}}", nonce);
        } catch (ClassNotFoundException e) {
            fail("FileNotFound", "class not found: " + className, nonce);
        } catch (Throwable e) {
            // Student Errors (ExceptionInInitializerError, StackOverflow,
            // NoClassDefFoundError) and even System.exit-adjacent Throwables
            // must still emit the result marker — a missing marker would be
            // scored ProtocolError (config) instead of a student failure.
            fail(e.getClass().getSimpleName(), String.valueOf(e.getMessage()), nonce);
        }
    }

    private static Object newInstance(Class<?> cls, boolean kotlin) throws Exception {
        if (kotlin) {
            Object singleton = kotlinSingleton(cls);
            if (singleton != null) return singleton;
        }
        Constructor<?> ctor = cls.getDeclaredConstructor();
        ctor.setAccessible(true);
        return ctor.newInstance();
    }

    /**
     * Kotlin singleton receivers compiled to JVM classes:
     * {@code object Foo} exposes {@code public static final Foo INSTANCE};
     * {@code class Foo { companion object } } indexes methods on
     * {@code Foo$Companion}, reachable through {@code Foo.Companion}.
     * Returns null when no singleton field applies so regular classes
     * still construct normally.
     */
    private static Object kotlinSingleton(Class<?> cls) {
        try {
            Field instance = cls.getDeclaredField("INSTANCE");
            if (Modifier.isStatic(instance.getModifiers())
                    && cls.isAssignableFrom(instance.getType())) {
                instance.setAccessible(true);
                Object value = instance.get(null);
                if (cls.isInstance(value)) return value;
            }
        } catch (Throwable ignored) {
            // No INSTANCE field or inaccessible — try the companion path.
        }
        String name = cls.getName();
        int idx = name.lastIndexOf('$');
        if (idx > 0) {
            String outerName = name.substring(0, idx);
            String innerName = name.substring(idx + 1);
            try {
                Class<?> outer = Class.forName(outerName, false, cls.getClassLoader());
                Field field = outer.getDeclaredField(innerName);
                if (Modifier.isStatic(field.getModifiers())
                        && cls.isAssignableFrom(field.getType())) {
                    field.setAccessible(true);
                    Object value = field.get(null);
                    if (cls.isInstance(value)) return value;
                }
            } catch (Throwable ignored) {
                // Not a companion-object class.
            }
        }
        return null;
    }

    private static void fail(String type, String message, String nonce) {
        printResult("{\"ok\":false,\"error\":{\"type\":" + Json.quote(type)
                + ",\"message\":" + Json.quote(message) + "}}", nonce);
    }

    private static void printResult(String json, String nonce) {
        // The nonce is never stored in a field — student code sharing
        // this JVM cannot recover it by reflection.
        System.out.println("__CORNMARK_RESULT__ "
                + (nonce == null ? "" : nonce + " ") + json);
    }

    // ------------------------------------------------------------------
    // literal → Java coercion
    // ------------------------------------------------------------------

    /**
     * Lower is a better literal→parameter match; -1 means incompatible.
     * Mirrors {@link #coerceOne}'s acceptance rules so scoring and
     * coercion can never disagree about what is callable.
     */
    private static int matchCost(java.lang.reflect.Type type, Object value) {
        Class<?> param = rawType(type);
        if (value == null) return param.isPrimitive() ? -1 : 0;
        Class<?> vc = value.getClass();
        if (param == vc) return 0;
        if (param.isInstance(value)
                || (param == List.class && vc == ArrayList.class)
                || (param == Set.class && vc == LinkedHashSet.class)
                || (param == Map.class && vc == LinkedHashMap.class)) {
            // Widening reference; generic element cost adds a small penalty.
            int base = 1;
            if (type instanceof ParameterizedType pt
                    && (param == List.class || param == Set.class || param == Map.class)) {
                base += 1;
            }
            return base;
        }
        if ((Number.class.isAssignableFrom(param) || param.isPrimitive())
                && value instanceof Number) {
            return 2;
        }
        if ((param == char.class || param == Character.class)
                && vc == String.class && ((String) value).length() == 1) {
            return 3;
        }
        return -1;
    }

    private static Object[] coerce(java.lang.reflect.Type[] params, List<Object> literals)
            throws IllegalArgumentException {
        Object[] out = new Object[params.length];
        for (int i = 0; i < params.length; i++) {
            out[i] = coerceOne(params[i], literals.get(i));
        }
        return out;
    }

    private static Class<?> rawType(java.lang.reflect.Type t) {
        if (t instanceof Class<?> c) return c;
        if (t instanceof ParameterizedType pt) return (Class<?>) pt.getRawType();
        return Object.class;
    }

    private static Object coerceOne(java.lang.reflect.Type type, Object value) {
        Class<?> param = rawType(type);
        if (value == null) {
            if (param.isPrimitive())
                throw new IllegalArgumentException("null for primitive " + param);
            return null;
        }
        Class<?> vc = value.getClass();
        // Collections: coerce elements using the generic type argument so
        // List<Integer> gets Integer elements, not raw Longs.
        if (param == List.class && value instanceof List<?> src
                && type instanceof ParameterizedType pt) {
            java.lang.reflect.Type elem = pt.getActualTypeArguments()[0];
            List<Object> out = new ArrayList<>(src.size());
            for (Object o : src) out.add(coerceOne(elem, o));
            return out;
        }
        if (param == Set.class && value instanceof Set<?> src
                && type instanceof ParameterizedType pt) {
            java.lang.reflect.Type elem = pt.getActualTypeArguments()[0];
            Set<Object> out = new LinkedHashSet<>();
            for (Object o : src) out.add(coerceOne(elem, o));
            return out;
        }
        if (param == Map.class && value instanceof Map<?, ?> src
                && type instanceof ParameterizedType pt) {
            java.lang.reflect.Type[] ta = pt.getActualTypeArguments();
            Map<Object, Object> out = new LinkedHashMap<>();
            for (Map.Entry<?, ?> e : src.entrySet())
                out.put(coerceOne(ta[0], e.getKey()), coerceOne(ta[1], e.getValue()));
            return out;
        }
        if (param == Object.class || param.isInstance(value)
                || (param == List.class && vc == ArrayList.class)
                || (param == Set.class && vc == LinkedHashSet.class)
                || (param == Map.class && vc == LinkedHashMap.class)) {
            return value;
        }
        if (param == String.class && vc == String.class) return value;
        if (param == boolean.class || param == Boolean.class) {
            if (vc == Boolean.class) return value;
        }
        if (param == char.class || param == Character.class) {
            if (vc == String.class && ((String) value).length() == 1)
                return ((String) value).charAt(0);
        }
        if (Number.class.isAssignableFrom(param) || param.isPrimitive()) {
            if (value instanceof Number n) {
                if (param == double.class || param == Double.class) return n.doubleValue();
                if (param == float.class || param == Float.class) return n.floatValue();
                if (param == long.class || param == Long.class) return n.longValue();
                if (param == int.class || param == Integer.class) {
                    long v = n.longValue();
                    if (v < Integer.MIN_VALUE || v > Integer.MAX_VALUE)
                        throw new IllegalArgumentException("int out of range");
                    return (int) v;
                }
                if (param == short.class || param == Short.class) {
                    long v = n.longValue();
                    if (v < Short.MIN_VALUE || v > Short.MAX_VALUE)
                        throw new IllegalArgumentException("short out of range");
                    return (short) v;
                }
                if (param == byte.class || param == Byte.class) {
                    long v = n.longValue();
                    if (v < Byte.MIN_VALUE || v > Byte.MAX_VALUE)
                        throw new IllegalArgumentException("byte out of range");
                    return (byte) v;
                }
                if (param == BigInteger.class) return BigInteger.valueOf(n.longValue());
            }
        }
        throw new IllegalArgumentException(
                "cannot pass " + vc.getSimpleName() + " to " + param.getSimpleName());
    }

    // ------------------------------------------------------------------
    // result → tagged JSON (mirrors cornmark_runner/literals.py)
    // ------------------------------------------------------------------

    private static Object encode(Object value) {
        if (value == null) {
            Map<String, Object> none = new LinkedHashMap<>();
            none.put("t", "none");
            none.put("v", null);
            return none;
        }
        if (value instanceof Boolean b) return Map.of("t", "bool", "v", b);
        if (value instanceof Byte || value instanceof Short
                || value instanceof Integer || value instanceof Long
                || value instanceof BigInteger) {
            return Map.of("t", "int", "v", new java.math.BigDecimal(value.toString()));
        }
        if (value instanceof Float || value instanceof Double) {
            double d = ((Number) value).doubleValue();
            if (Double.isNaN(d) || Double.isInfinite(d))
                throw new IllegalStateException("non-finite float result");
            return Map.of("t", "float", "v", d);
        }
        if (value instanceof String s) return Map.of("t", "str", "v", s);
        if (value instanceof Character c) return Map.of("t", "str", "v", c.toString());
        if (value instanceof byte[] bytes) {
            return Map.of("t", "bytes", "v", Base64.getEncoder().encodeToString(bytes));
        }
        if (value instanceof Byte[] boxed) {
            byte[] b = new byte[boxed.length];
            for (int i = 0; i < b.length; i++) b[i] = boxed[i];
            return Map.of("t", "bytes", "v", Base64.getEncoder().encodeToString(b));
        }
        if (value instanceof Map<?, ?> map) {
            List<List<Object>> items = new ArrayList<>();
            for (Map.Entry<?, ?> e : map.entrySet()) {
                items.add(List.of(encode(e.getKey()), encode(e.getValue())));
            }
            items.sort(Comparator.comparing(Json::write));
            return Map.of("t", "dict", "v", items);
        }
        if (value instanceof Set<?> set) {
            List<Object> items = new ArrayList<>();
            for (Object o : set) items.add(encode(o));
            items.sort(Comparator.comparing(Json::write));
            return Map.of("t", "set", "v", items);
        }
        if (value instanceof Collection<?> col) {
            List<Object> items = new ArrayList<>();
            for (Object o : col) items.add(encode(o));
            return Map.of("t", "list", "v", items);
        }
        if (value.getClass().isArray()) {
            int len = Array.getLength(value);
            List<Object> items = new ArrayList<>(len);
            for (int i = 0; i < len; i++) items.add(encode(Array.get(value, i)));
            return Map.of("t", "list", "v", items);
        }
        throw new IllegalStateException(
                "unsupported result type: " + value.getClass().getName());
    }

    // ------------------------------------------------------------------
    // minimal JSON writer/parser
    // ------------------------------------------------------------------

    static final class Json {
        static String quote(String s) {
            StringBuilder b = new StringBuilder("\"");
            for (int i = 0; i < s.length(); i++) {
                char c = s.charAt(i);
                switch (c) {
                    case '"' -> b.append("\\\"");
                    case '\\' -> b.append("\\\\");
                    case '\n' -> b.append("\\n");
                    case '\r' -> b.append("\\r");
                    case '\t' -> b.append("\\t");
                    case '\b' -> b.append("\\b");
                    case '\f' -> b.append("\\f");
                    default -> {
                        if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
                        else b.append(c);
                    }
                }
            }
            return b.append('"').toString();
        }

        @SuppressWarnings("unchecked")
        static String write(Object v) {
            StringBuilder b = new StringBuilder();
            writeInto(v, b);
            return b.toString();
        }

        private static void writeInto(Object v, StringBuilder b) {
            if (v == null) { b.append("null"); return; }
            if (v instanceof String s) { b.append(quote(s)); return; }
            if (v instanceof Boolean bool) { b.append(bool); return; }
            if (v instanceof java.math.BigDecimal bd) { b.append(bd.toPlainString()); return; }
            if (v instanceof Number n) { b.append(n); return; }
            if (v instanceof Map<?, ?> map) {
                b.append('{');
                boolean first = true;
                for (Map.Entry<?, ?> e : map.entrySet()) {
                    if (!first) b.append(',');
                    first = false;
                    writeInto(e.getKey(), b);
                    b.append(':');
                    writeInto(e.getValue(), b);
                }
                b.append('}');
                return;
            }
            if (v instanceof List<?> list) {
                b.append('[');
                for (int i = 0; i < list.size(); i++) {
                    if (i > 0) b.append(',');
                    writeInto(list.get(i), b);
                }
                b.append(']');
                return;
            }
            if (v instanceof Set<?> set) {
                b.append('[');
                boolean first = true;
                for (Object o : set) {
                    if (!first) b.append(',');
                    first = false;
                    writeInto(o, b);
                }
                b.append(']');
                return;
            }
            b.append(quote(v.toString()));
        }

        static Map<String, Object> parseObject(String json) {
            Object v = new Parser(json).parse();
            @SuppressWarnings("unchecked")
            Map<String, Object> m = (Map<String, Object>) v;
            return m;
        }

        static final class Parser {
            private final String s;
            private int pos;

            Parser(String s) { this.s = s; }

            Object parse() {
                Object v = value();
                ws();
                if (pos != s.length()) throw new IllegalArgumentException("trailing JSON");
                return v;
            }

            private void ws() {
                while (pos < s.length() && Character.isWhitespace(s.charAt(pos))) pos++;
            }

            private Object value() {
                ws();
                if (pos >= s.length()) throw new IllegalArgumentException("unexpected end");
                char c = s.charAt(pos);
                return switch (c) {
                    case '{' -> object();
                    case '[' -> array();
                    case '"' -> string();
                    case 't' -> { expect("true"); yield Boolean.TRUE; }
                    case 'f' -> { expect("false"); yield Boolean.FALSE; }
                    case 'n' -> { expect("null"); yield null; }
                    default -> number();
                };
            }

            private void expect(String lit) {
                if (!s.startsWith(lit, pos))
                    throw new IllegalArgumentException("bad literal at " + pos);
                pos += lit.length();
            }

            private Map<String, Object> object() {
                pos++; // {
                Map<String, Object> m = new LinkedHashMap<>();
                ws();
                if (pos < s.length() && s.charAt(pos) == '}') { pos++; return m; }
                while (true) {
                    ws();
                    String key = string();
                    ws();
                    if (pos >= s.length() || s.charAt(pos) != ':')
                        throw new IllegalArgumentException("expected ':'");
                    pos++;
                    m.put(key, value());
                    ws();
                    if (pos >= s.length()) throw new IllegalArgumentException("unterminated object");
                    char c = s.charAt(pos++);
                    if (c == '}') return m;
                    if (c != ',') throw new IllegalArgumentException("expected ',' or '}'");
                }
            }

            private List<Object> array() {
                pos++; // [
                List<Object> l = new ArrayList<>();
                ws();
                if (pos < s.length() && s.charAt(pos) == ']') { pos++; return l; }
                while (true) {
                    l.add(value());
                    ws();
                    if (pos >= s.length()) throw new IllegalArgumentException("unterminated array");
                    char c = s.charAt(pos++);
                    if (c == ']') return l;
                    if (c != ',') throw new IllegalArgumentException("expected ',' or ']'");
                }
            }

            private String string() {
                if (pos >= s.length() || s.charAt(pos) != '"')
                    throw new IllegalArgumentException("expected string at " + pos);
                pos++;
                StringBuilder b = new StringBuilder();
                while (pos < s.length()) {
                    char c = s.charAt(pos++);
                    if (c == '"') return b.toString();
                    if (c == '\\') {
                        if (pos >= s.length()) break;
                        char e = s.charAt(pos++);
                        switch (e) {
                            case '"' -> b.append('"');
                            case '\\' -> b.append('\\');
                            case '/' -> b.append('/');
                            case 'b' -> b.append('\b');
                            case 'f' -> b.append('\f');
                            case 'n' -> b.append('\n');
                            case 'r' -> b.append('\r');
                            case 't' -> b.append('\t');
                            case 'u' -> {
                                if (pos + 4 > s.length())
                                    throw new IllegalArgumentException("bad \\u escape");
                                b.append((char) Integer.parseInt(s.substring(pos, pos + 4), 16));
                                pos += 4;
                            }
                            default -> throw new IllegalArgumentException("bad escape \\" + e);
                        }
                    } else {
                        b.append(c);
                    }
                }
                throw new IllegalArgumentException("unterminated string");
            }

            private Number number() {
                int start = pos;
                while (pos < s.length() && "-+.eE0123456789".indexOf(s.charAt(pos)) >= 0) pos++;
                if (start == pos) throw new IllegalArgumentException("expected value at " + pos);
                String tok = s.substring(start, pos);
                try {
                    if (tok.contains(".") || tok.contains("e") || tok.contains("E"))
                        return Double.parseDouble(tok);
                    return new java.math.BigDecimal(tok);
                } catch (NumberFormatException e) {
                    throw new IllegalArgumentException("bad number " + tok);
                }
            }
        }
    }

    // ------------------------------------------------------------------
    // Python-literal-syntax parser (subset of ast.literal_eval)
    // ------------------------------------------------------------------

    static final class Literals {
        private final String s;
        private int pos;

        private Literals(String s) { this.s = s; }

        static Object parse(String src) {
            Literals p = new Literals(src);
            p.ws();
            Object v = p.value();
            p.ws();
            if (p.pos != p.s.length())
                throw new IllegalArgumentException("trailing characters in literal");
            return v;
        }

        private void ws() {
            while (pos < s.length() && Character.isWhitespace(s.charAt(pos))) pos++;
        }

        private void expect(char c) {
            ws();
            if (pos >= s.length() || s.charAt(pos) != c)
                throw new IllegalArgumentException("expected '" + c + "'");
            pos++;
        }

        private boolean eat(char c) {
            ws();
            if (pos < s.length() && s.charAt(pos) == c) { pos++; return true; }
            return false;
        }

        private Object value() {
            ws();
            if (pos >= s.length()) throw new IllegalArgumentException("empty literal");
            char c = s.charAt(pos);
            return switch (c) {
                case '\'', '"' -> string();
                case '[' -> list('[', ']');
                case '(' -> tupleOrParen();
                case '{' -> brace();
                case 'T' -> { expectWord("True"); yield Boolean.TRUE; }
                case 'F' -> { expectWord("False"); yield Boolean.FALSE; }
                case 'N' -> { expectWord("None"); yield null; }
                case '-' -> { pos++; yield negate(); }
                default -> {
                    if (Character.isDigit(c) || c == '.') yield number();
                    throw new IllegalArgumentException("unsupported literal at " + pos);
                }
            };
        }

        private void expectWord(String w) {
            if (!s.startsWith(w, pos))
                throw new IllegalArgumentException("bad literal at " + pos);
            pos += w.length();
        }

        private Object negate() {
            Object v = value();
            if (v instanceof Long l) return -l;
            if (v instanceof java.math.BigDecimal d) return d.negate();
            if (v instanceof Double d) return -d;
            throw new IllegalArgumentException("cannot negate " + v);
        }

        private String string() {
            char quote = s.charAt(pos++);
            // Reject triple-quoted for simplicity (rare in test args).
            if (pos + 1 < s.length() && s.charAt(pos) == quote && s.charAt(pos + 1) == quote)
                throw new IllegalArgumentException("triple-quoted strings unsupported");
            StringBuilder b = new StringBuilder();
            while (pos < s.length()) {
                char c = s.charAt(pos++);
                if (c == quote) return b.toString();
                if (c == '\\') {
                    if (pos >= s.length()) break;
                    char e = s.charAt(pos++);
                    switch (e) {
                        case 'n' -> b.append('\n');
                        case 't' -> b.append('\t');
                        case 'r' -> b.append('\r');
                        case 'b' -> b.append('\b');
                        case 'f' -> b.append('\f');
                        case 'v' -> b.append('\u000b');
                        case 'a' -> b.append('\u0007');
                        case '0' -> b.append('\0');
                        case '\\' -> b.append('\\');
                        case '\'' -> b.append('\'');
                        case '"' -> b.append('"');
                        case 'x' -> {
                            if (pos + 2 > s.length())
                                throw new IllegalArgumentException("bad \\x escape");
                            b.append((char) Integer.parseInt(s.substring(pos, pos + 2), 16));
                            pos += 2;
                        }
                        case 'u' -> {
                            if (pos + 4 > s.length())
                                throw new IllegalArgumentException("bad \\u escape");
                            b.append((char) Integer.parseInt(s.substring(pos, pos + 4), 16));
                            pos += 4;
                        }
                        case '\n' -> { /* line continuation: skip */ }
                        default -> throw new IllegalArgumentException("bad escape \\" + e);
                    }
                } else {
                    b.append(c);
                }
            }
            throw new IllegalArgumentException("unterminated string");
        }

        private Object list(char open, char close) {
            pos++; // consume open
            List<Object> items = new ArrayList<>();
            ws();
            if (pos < s.length() && s.charAt(pos) == close) { pos++; return items; }
            while (true) {
                items.add(value());
                if (eat(',')) {
                    ws();
                    if (pos < s.length() && s.charAt(pos) == close) { pos++; return items; }
                    continue;
                }
                expect(close);
                return items;
            }
        }

        private Object tupleOrParen() {
            pos++; // (
            ws();
            if (pos < s.length() && s.charAt(pos) == ')') { pos++; return List.of(); }
            List<Object> items = new ArrayList<>();
            boolean trailingComma = false;
            while (true) {
                items.add(value());
                trailingComma = false;
                if (eat(',')) {
                    trailingComma = true;
                    ws();
                    if (pos < s.length() && s.charAt(pos) == ')') { pos++; break; }
                    continue;
                }
                expect(')');
                break;
            }
            // "(x)" is just x; "(x,)" and "(x, y)" are lists.
            if (items.size() == 1 && !trailingComma) return items.get(0);
            return items;
        }

        private Object brace() {
            pos++; // {
            ws();
            if (pos < s.length() && s.charAt(pos) == '}') { pos++; return new LinkedHashMap<String, Object>(); }
            // Peek: dict {k: v} vs set {a, b}
            int save = pos;
            Object first = value();
            ws();
            if (pos < s.length() && s.charAt(pos) == ':') {
                LinkedHashMap<Object, Object> map = new LinkedHashMap<>();
                map.put(first, pairValue());
                while (eat(',')) {
                    Object k = value();
                    expect(':');
                    map.put(k, value());
                }
                expect('}');
                return map;
            }
            // set literal
            pos = save;
            Set<Object> set = new LinkedHashSet<>();
            while (true) {
                set.add(value());
                if (eat(',')) {
                    ws();
                    if (pos < s.length() && s.charAt(pos) == '}') { pos++; break; }
                    continue;
                }
                expect('}');
                break;
            }
            return set;
        }

        private Object pairValue() {
            expect(':');
            return value();
        }

        private Object number() {
            int start = pos;
            boolean isFloat = false;
            if (pos < s.length() && s.charAt(pos) == '0'
                    && pos + 1 < s.length()
                    && "xXbBoO".indexOf(s.charAt(pos + 1)) >= 0) {
                pos += 2;
                while (pos < s.length()
                        && (Character.isLetterOrDigit(s.charAt(pos)) || s.charAt(pos) == '_'))
                    pos++;
            } else {
                while (pos < s.length()
                        && (Character.isDigit(s.charAt(pos)) || s.charAt(pos) == '_'))
                    pos++;
                if (pos < s.length() && s.charAt(pos) == '.') {
                    isFloat = true;
                    pos++;
                    while (pos < s.length()
                            && (Character.isDigit(s.charAt(pos)) || s.charAt(pos) == '_'))
                        pos++;
                }
                if (pos < s.length() && "eE".indexOf(s.charAt(pos)) >= 0) {
                    isFloat = true;
                    pos++;
                    if (pos < s.length() && "+-".indexOf(s.charAt(pos)) >= 0) pos++;
                    while (pos < s.length() && Character.isDigit(s.charAt(pos))) pos++;
                }
                // complex suffix 1j / 1.5j → unsupported
                if (pos < s.length() && "jJ".indexOf(s.charAt(pos)) >= 0)
                    throw new IllegalArgumentException("complex literals unsupported");
            }
            String tok = s.substring(start, pos).replace("_", "");
            if (tok.isEmpty()) throw new IllegalArgumentException("bad number");
            try {
                if (isFloat) return Double.parseDouble(tok);
                if (tok.startsWith("0x") || tok.startsWith("0X"))
                    return new java.math.BigInteger(tok.substring(2), 16);
                if (tok.startsWith("0b") || tok.startsWith("0B"))
                    return new java.math.BigInteger(tok.substring(2), 2);
                if (tok.startsWith("0o") || tok.startsWith("0O"))
                    return new java.math.BigInteger(tok.substring(2), 8);
                if (tok.length() > 1 && tok.startsWith("0")) {
                    // Python 3 rejects legacy octal; treat leading-zero as decimal
                    // only when it contains 8/9 — simplest: BigInteger decimal.
                    return new java.math.BigInteger(tok);
                }
                return Long.parseLong(tok);
            } catch (NumberFormatException e) {
                throw new IllegalArgumentException("bad number " + tok);
            }
        }
    }
}
