// Trusted CornMark Swift support — compiled into every generated worker
// and CLI/unit-test binary. Shipped inside the sandbox image's
// cornmark_runner package; students never edit it.
//
// Provides:
//   - CmJSON: a small JSON parser producing a typed tree. Hand-rolled
//     (not JSONSerialization) so integer literals keep exact Int64
//     semantics and the decoder never sees NSNumber ambiguity.
//   - CmTagged: the tagged-JSON literal codec mirroring
//     cornmark_runner.literals — {"t": <tag>, "v": <payload>} with tags
//     none/bool/int/float/str/list/tuple/set/dict. bytes/complex have no
//     Swift literal mapping and are rejected.
//   - cmEmit*/cmJsonString helpers for the nonce-tagged
//     __CORNMARK_RESULT__ worker protocol.
//
// Compiled with -swift-version 5 so student code keeps Swift 5 language
// semantics (no strict-concurrency diagnostics).

#if canImport(Glibc)
import Glibc
#elseif canImport(Darwin)
import Darwin
#endif

// MARK: - JSON tree + parser

indirect enum CmJSON {
    case object([String: CmJSON])
    case array([CmJSON])
    case string(String)
    case int(Int64)
    case double(Double)
    case bool(Bool)
    case null
}

struct CmParseError: Error {
    let message: String
}

struct CmJSONParser {
    private var scalars: [Unicode.Scalar]
    private var i = 0

    init(_ text: String) {
        scalars = Array(text.unicodeScalars)
    }

    static func parse(_ text: String) throws -> CmJSON {
        var p = CmJSONParser(text)
        p.skipWhitespace()
        let value = try p.parseValue()
        p.skipWhitespace()
        guard p.i == p.scalars.count else {
            throw CmParseError(message: "trailing data after JSON value")
        }
        return value
    }

    private func peek(_ offset: Int = 0) -> Unicode.Scalar? {
        let j = i + offset
        return j < scalars.count ? scalars[j] : nil
    }

    private mutating func skipWhitespace() {
        while let c = peek(), c == " " || c == "\t" || c == "\n" || c == "\r" {
            i += 1
        }
    }

    private mutating func expect(_ c: Unicode.Scalar) throws {
        guard peek() == c else {
            throw CmParseError(message: "expected '\(c)'")
        }
        i += 1
    }

    private mutating func parseValue() throws -> CmJSON {
        skipWhitespace()
        guard let c = peek() else {
            throw CmParseError(message: "unexpected end of input")
        }
        switch c {
        case "{":
            return try parseObject()
        case "[":
            return try parseArray()
        case "\"":
            return .string(try parseString())
        case "t":
            try consumeWord("true")
            return .bool(true)
        case "f":
            try consumeWord("false")
            return .bool(false)
        case "n":
            try consumeWord("null")
            return .null
        default:
            return try parseNumber()
        }
    }

    private mutating func consumeWord(_ word: String) throws {
        for scalar in word.unicodeScalars {
            guard peek() == scalar else {
                throw CmParseError(message: "invalid literal")
            }
            i += 1
        }
    }

    private mutating func parseNumber() throws -> CmJSON {
        let start = i
        if peek() == "-" {
            i += 1
        }
        while let c = peek(), c == "0" || c == "1" || c == "2" || c == "3" || c == "4"
            || c == "5" || c == "6" || c == "7" || c == "8" || c == "9"
        {
            i += 1
        }
        if peek() == "." {
            i += 1
            while let c = peek(), c == "0" || c == "1" || c == "2" || c == "3" || c == "4"
                || c == "5" || c == "6" || c == "7" || c == "8" || c == "9"
            {
                i += 1
            }
        }
        if let c = peek(), c == "e" || c == "E" {
            i += 1
            if let s = peek(), s == "+" || s == "-" {
                i += 1
            }
            while let c = peek(), c == "0" || c == "1" || c == "2" || c == "3" || c == "4"
                || c == "5" || c == "6" || c == "7" || c == "8" || c == "9"
            {
                i += 1
            }
        }
        let text = String(String.UnicodeScalarView(scalars[start..<i]))
        if let iv = Int64(text) {
            return .int(iv)
        }
        if let dv = Double(text) {
            return .double(dv)
        }
        throw CmParseError(message: "invalid number")
    }

    private mutating func parseString() throws -> String {
        try expect("\"")
        var out = String.UnicodeScalarView()
        while true {
            guard let c = peek() else {
                throw CmParseError(message: "unterminated string")
            }
            i += 1
            if c == "\"" {
                return String(out)
            }
            if c == "\\" {
                guard let esc = peek() else {
                    throw CmParseError(message: "unterminated escape")
                }
                i += 1
                switch esc {
                case "\"": out.append("\"")
                case "\\": out.append("\\")
                case "/": out.append("/")
                case "b": out.append("\u{08}")
                case "f": out.append("\u{0C}")
                case "n": out.append("\n")
                case "r": out.append("\r")
                case "t": out.append("\t")
                case "u":
                    let cp = try parseUnicodeEscape()
                    out.append(cp)
                default:
                    throw CmParseError(message: "invalid escape")
                }
                continue
            }
            if c.value < 0x20 {
                throw CmParseError(message: "control character in string")
            }
            out.append(c)
        }
    }

    private mutating func parseUnicodeEscape() throws -> Unicode.Scalar {
        var value: UInt32 = 0
        for _ in 0..<4 {
            guard let c = peek() else {
                throw CmParseError(message: "short unicode escape")
            }
            i += 1
            let digit: UInt32
            switch c {
            case "0"..."9": digit = c.value - 48
            case "a"..."f": digit = c.value - 87
            case "A"..."F": digit = c.value - 55
            default: throw CmParseError(message: "bad unicode escape")
            }
            value = value * 16 + digit
        }
        // Combine UTF-16 surrogate pairs.
        if value >= 0xD800 && value <= 0xDBFF {
            guard peek() == "\\", peek(1) == "u" else {
                throw CmParseError(message: "lone high surrogate")
            }
            i += 2
            var low: UInt32 = 0
            for _ in 0..<4 {
                guard let c = peek() else {
                    throw CmParseError(message: "short unicode escape")
                }
                i += 1
                let digit: UInt32
                switch c {
                case "0"..."9": digit = c.value - 48
                case "a"..."f": digit = c.value - 87
                case "A"..."F": digit = c.value - 55
                default: throw CmParseError(message: "bad unicode escape")
                }
                low = low * 16 + digit
            }
            guard low >= 0xDC00 && low <= 0xDFFF else {
                throw CmParseError(message: "bad low surrogate")
            }
            value = 0x10000 + ((value - 0xD800) << 10) + (low - 0xDC00)
        } else if value >= 0xDC00 && value <= 0xDFFF {
            throw CmParseError(message: "lone low surrogate")
        }
        guard let scalar = Unicode.Scalar(value) else {
            throw CmParseError(message: "invalid unicode scalar")
        }
        return scalar
    }

    private mutating func parseArray() throws -> CmJSON {
        try expect("[")
        var items: [CmJSON] = []
        skipWhitespace()
        if peek() == "]" {
            i += 1
            return .array(items)
        }
        while true {
            items.append(try parseValue())
            skipWhitespace()
            guard let c = peek() else {
                throw CmParseError(message: "unterminated array")
            }
            i += 1
            if c == "]" {
                return .array(items)
            }
            guard c == "," else {
                throw CmParseError(message: "expected ',' or ']'")
            }
        }
    }

    private mutating func parseObject() throws -> CmJSON {
        try expect("{")
        var items: [String: CmJSON] = [:]
        skipWhitespace()
        if peek() == "}" {
            i += 1
            return .object(items)
        }
        while true {
            skipWhitespace()
            guard peek() == "\"" else {
                throw CmParseError(message: "expected object key")
            }
            let key = try parseString()
            skipWhitespace()
            try expect(":")
            let value = try parseValue()
            items[key] = value
            skipWhitespace()
            guard let c = peek() else {
                throw CmParseError(message: "unterminated object")
            }
            i += 1
            if c == "}" {
                return .object(items)
            }
            guard c == "," else {
                throw CmParseError(message: "expected ',' or '}'")
            }
        }
    }
}

// MARK: - tagged literal codec

enum CmTagError: Error {
    /// Argument/value could not be decoded for the target type.
    case badLiteral(String)
    /// A result value could not be encoded (e.g. non-finite float).
    case badResult(String)
}

/// Unwrap a tagged document {"t": tag, "v": payload}.
private func cmTagAndPayload(_ node: CmJSON) throws -> (String, CmJSON) {
    guard case .object(let obj) = node,
          case .string(let tag)? = obj["t"],
          let payload = obj["v"]
    else {
        throw CmTagError.badLiteral("malformed tagged value")
    }
    return (tag, payload)
}

protocol CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> Self
    /// JSON text of this value's tagged document.
    func cmTagged() throws -> String
}

extension Int: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> Int {
        // Out-of-range literals (Python ints are unbounded) throw
        // badLiteral, which the harness reports as a case failure.
        let (tag, payload) = try cmTagAndPayload(node)
        guard tag == "int", case .int(let value) = payload, let result = Int(exactly: value) else {
            throw CmTagError.badLiteral("expected int")
        }
        return result
    }
    func cmTagged() throws -> String {
        "{\"t\":\"int\",\"v\":\(self)}"
    }
}

extension Double: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> Double {
        let (tag, payload) = try cmTagAndPayload(node)
        switch (tag, payload) {
        case ("float", .double(let d)), ("int", .double(let d)):
            return d
        case ("float", .int(let i)), ("int", .int(let i)):
            return Double(i)
        default:
            throw CmTagError.badLiteral("expected number")
        }
    }
    func cmTagged() throws -> String {
        guard isFinite else {
            throw CmTagError.badResult("non-finite float result")
        }
        return "{\"t\":\"float\",\"v\":\(self)}"
    }
}

extension Float: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> Float {
        let (tag, payload) = try cmTagAndPayload(node)
        switch (tag, payload) {
        case ("float", .double(let d)), ("int", .double(let d)):
            return Float(d)
        case ("float", .int(let i)), ("int", .int(let i)):
            return Float(i)
        default:
            throw CmTagError.badLiteral("expected number")
        }
    }
    func cmTagged() throws -> String {
        guard isFinite else {
            throw CmTagError.badResult("non-finite float result")
        }
        // Emitted as the exact Double expansion of the Float, so an
        // expected literal must match that value precisely (0.1f is
        // 0.10000000149011612 as a Double).
        return "{\"t\":\"float\",\"v\":\(Double(self))}"
    }
}

extension Bool: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> Bool {
        let (tag, payload) = try cmTagAndPayload(node)
        guard tag == "bool", case .bool(let value) = payload else {
            throw CmTagError.badLiteral("expected bool")
        }
        return value
    }
    func cmTagged() throws -> String {
        "{\"t\":\"bool\",\"v\":\(self ? "true" : "false")}"
    }
}

extension String: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> String {
        let (tag, payload) = try cmTagAndPayload(node)
        guard tag == "str", case .string(let value) = payload else {
            throw CmTagError.badLiteral("expected string")
        }
        return value
    }
    func cmTagged() throws -> String {
        "{\"t\":\"str\",\"v\":\(cmJsonString(self))}"
    }
}

extension Character: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> Character {
        let (tag, payload) = try cmTagAndPayload(node)
        guard tag == "str", case .string(let value) = payload, value.count == 1 else {
            throw CmTagError.badLiteral("expected single character")
        }
        return value.first!
    }
    func cmTagged() throws -> String {
        "{\"t\":\"str\",\"v\":\(cmJsonString(String(self)))}"
    }
}

extension Array: CmTagged where Element: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> [Element] {
        let (tag, payload) = try cmTagAndPayload(node)
        guard tag == "list" || tag == "tuple" || tag == "set",
              case .array(let items) = payload
        else {
            throw CmTagError.badLiteral("expected list")
        }
        return try items.map { try Element.cmFrom($0) }
    }
    func cmTagged() throws -> String {
        var parts: [String] = []
        parts.reserveCapacity(count)
        for element in self {
            parts.append(try element.cmTagged())
        }
        return "{\"t\":\"list\",\"v\":[\(parts.joined(separator: ","))]}"
    }
}

extension Dictionary: CmTagged where Key == String, Value: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> [String: Value] {
        let (tag, payload) = try cmTagAndPayload(node)
        guard tag == "dict", case .array(let pairs) = payload else {
            throw CmTagError.badLiteral("expected dict")
        }
        var result: [String: Value] = [:]
        result.reserveCapacity(pairs.count)
        for pair in pairs {
            guard case .array(let kv) = pair, kv.count == 2 else {
                throw CmTagError.badLiteral("malformed dict pair")
            }
            let (keyTag, keyPayload) = try cmTagAndPayload(kv[0])
            guard keyTag == "str", case .string(let key) = keyPayload else {
                throw CmTagError.badLiteral("dict key is not a string")
            }
            result[key] = try Value.cmFrom(kv[1])
        }
        return result
    }
    func cmTagged() throws -> String {
        var parts: [String] = []
        parts.reserveCapacity(count)
        for (key, value) in self {
            let keyDoc = "{\"t\":\"str\",\"v\":\(cmJsonString(key))}"
            parts.append("[\(keyDoc),\(try value.cmTagged())]")
        }
        return "{\"t\":\"dict\",\"v\":[\(parts.joined(separator: ","))]}"
    }
}

extension Set: CmTagged where Element: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> Set<Element> {
        let (tag, payload) = try cmTagAndPayload(node)
        guard tag == "set", case .array(let items) = payload else {
            throw CmTagError.badLiteral("expected set")
        }
        return try Set(items.map { try Element.cmFrom($0) })
    }
    func cmTagged() throws -> String {
        var parts: [String] = []
        parts.reserveCapacity(count)
        for element in self {
            parts.append(try element.cmTagged())
        }
        return "{\"t\":\"set\",\"v\":[\(parts.joined(separator: ","))]}"
    }
}

extension Optional: CmTagged where Wrapped: CmTagged {
    static func cmFrom(_ node: CmJSON) throws -> Wrapped? {
        let (tag, _) = try cmTagAndPayload(node)
        if tag == "none" {
            return nil
        }
        return try Wrapped.cmFrom(node)
    }
    func cmTagged() throws -> String {
        switch self {
        case .none:
            return "{\"t\":\"none\",\"v\":null}"
        case .some(let wrapped):
            return try wrapped.cmTagged()
        }
    }
}

// MARK: - JSON string escaping + worker protocol

private let cmHexDigits = Array("0123456789abcdef".unicodeScalars)

/// Minimal JSON string escaper (quotes, backslash, control chars).
/// Non-ASCII passes through as UTF-8 — valid JSON and matches the
/// Python side's ``json.dumps(..., ensure_ascii=False)`` tolerance.
func cmJsonString(_ value: String) -> String {
    var out = "\""
    for scalar in value.unicodeScalars {
        switch scalar {
        case "\"": out += "\\\""
        case "\\": out += "\\\\"
        case "\n": out += "\\n"
        case "\r": out += "\\r"
        case "\t": out += "\\t"
        case "\u{08}": out += "\\b"
        case "\u{0C}": out += "\\f"
        default:
            if scalar.value < 0x20 {
                out += "\\u00"
                out.unicodeScalars.append(cmHexDigits[Int(scalar.value >> 4)])
                out.unicodeScalars.append(cmHexDigits[Int(scalar.value & 0xF)])
            } else {
                out.unicodeScalars.append(scalar)
            }
        }
    }
    return out + "\""
}

/// stderr sink for harness/driver diagnostics (never the result stream).
struct CmStderr: TextOutputStream {
    mutating func write(_ string: String) {
        fputs(string, stderr)
    }
}

func cmEmit(_ nonce: String, _ json: String) {
    print("__CORNMARK_RESULT__ \(nonce) \(json)")
}

func cmEmitOK(nonce: String, resultTagged: String) {
    cmEmit(nonce, "{\"ok\":true,\"result\":" + resultTagged + "}")
}

func cmEmitError(nonce: String, type: String, message: String) {
    let bounded = String(message.prefix(2000))
    cmEmit(
        nonce,
        "{\"ok\":false,\"error\":{\"type\":" + cmJsonString(type)
            + ",\"message\":" + cmJsonString(bounded) + "}}"
    )
}
