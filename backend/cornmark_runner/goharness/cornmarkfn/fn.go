// Package cornmarkfn implements the CornMark Go function-test worker
// protocol. It is trusted runner tooling copied into the per-run test
// module by go_harness.py — it decodes tagged-literal arguments,
// invokes the target function through reflection, and emits
// nonce-tagged result markers on stdout.
package cornmarkfn

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"os"
	"reflect"
	"sort"
)

const markerPrefix = "__CORNMARK_RESULT__ "

type caseEntry struct {
	Nonce       string            `json:"nonce"`
	Arguments   []json.RawMessage `json:"arguments"`
	WorkerError *struct {
		Type    string `json:"type"`
		Message string `json:"message"`
	} `json:"worker_error"`
}

func emit(nonce string, payload map[string]interface{}) {
	data, err := json.Marshal(payload)
	if err != nil {
		data = []byte(`{"ok":false,"error":{"type":"ProtocolError","message":"marshal failed"}}`)
	}
	fmt.Printf("%s%s %s\n", markerPrefix, nonce, data)
}

func workerErr(nonce string, typ, msg string) {
	emit(nonce, map[string]interface{}{
		"ok":    false,
		"error": map[string]interface{}{"type": typ, "message": msg},
	})
}

// Run executes every case delivered on src (a JSON array, drained
// fully before any student code runs so nonces/arguments never touch
// the filesystem) against fn and emits one result marker per case. fn
// must be a function value; argument conversion and result encoding
// failures become per-case worker errors, never test failures.
func Run(fn interface{}, src io.Reader) {
	fv := reflect.ValueOf(fn)
	data, err := io.ReadAll(src)
	if err != nil {
		fmt.Fprintf(os.Stderr, "cornmarkfn: cannot read cases: %v\n", err)
		return
	}
	var entries []caseEntry
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	if err := dec.Decode(&entries); err != nil {
		fmt.Fprintf(os.Stderr, "cornmarkfn: bad cases JSON: %v\n", err)
		return
	}
	for _, entry := range entries {
		if entry.WorkerError != nil {
			workerErr(entry.Nonce, entry.WorkerError.Type, entry.WorkerError.Message)
			continue
		}
		runCase(fv, entry)
	}
}

func runCase(fv reflect.Value, entry caseEntry) {
	if fv.Kind() != reflect.Func {
		workerErr(entry.Nonce, "TypeError", "target is not a function")
		return
	}
	ft := fv.Type()
	if ft.IsVariadic() {
		workerErr(entry.Nonce, "TypeError", "variadic functions are not supported")
		return
	}
	if len(entry.Arguments) != ft.NumIn() {
		workerErr(entry.Nonce, "TypeError",
			fmt.Sprintf("expected %d argument(s), got %d", ft.NumIn(), len(entry.Arguments)))
		return
	}
	args := make([]reflect.Value, 0, ft.NumIn())
	for i, raw := range entry.Arguments {
		v, err := decodeTagged(raw)
		if err != nil {
			workerErr(entry.Nonce, "TypeError", err.Error())
			return
		}
		cv, err := convert(v, ft.In(i))
		if err != nil {
			workerErr(entry.Nonce, "TypeError", err.Error())
			return
		}
		args = append(args, cv)
	}
	out, err := call(fv, args)
	if err != nil {
		workerErr(entry.Nonce, "Panic", err.Error())
		return
	}
	if ft.NumOut() == 0 {
		emit(entry.Nonce, map[string]interface{}{
			"ok":     true,
			"result": map[string]interface{}{"t": "none", "v": nil},
		})
		return
	}
	enc, err := encodeValue(out[0], 0)
	if err != nil {
		workerErr(entry.Nonce, "UnsupportedResult", err.Error())
		return
	}
	emit(entry.Nonce, map[string]interface{}{"ok": true, "result": enc})
}

func call(fv reflect.Value, args []reflect.Value) (out []reflect.Value, err error) {
	defer func() {
		if r := recover(); r != nil {
			err = fmt.Errorf("%v", r)
		}
	}()
	return fv.Call(args), nil
}

// --- tagged-literal decoding -------------------------------------------

func decodeTagged(raw json.RawMessage) (interface{}, error) {
	var node interface{}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if err := dec.Decode(&node); err != nil {
		return nil, fmt.Errorf("malformed argument encoding")
	}
	m, ok := node.(map[string]interface{})
	if !ok {
		return nil, fmt.Errorf("malformed argument encoding")
	}
	tag, _ := m["t"].(string)
	v := m["v"]
	switch tag {
	case "none":
		return nil, nil
	case "bool":
		b, ok := v.(bool)
		if !ok {
			return nil, fmt.Errorf("malformed bool")
		}
		return b, nil
	case "int":
		return toInt(v)
	case "float":
		f, err := toFloat(v)
		if err != nil {
			return nil, err
		}
		return f, nil
	case "str":
		s, ok := v.(string)
		if !ok {
			return nil, fmt.Errorf("malformed string")
		}
		return s, nil
	case "bytes":
		s, ok := v.(string)
		if !ok {
			return nil, fmt.Errorf("malformed bytes")
		}
		b, err := base64.StdEncoding.DecodeString(s)
		if err != nil {
			return nil, fmt.Errorf("malformed bytes")
		}
		return b, nil
	case "list", "tuple", "set":
		items, ok := v.([]interface{})
		if !ok {
			return nil, fmt.Errorf("malformed list")
		}
		out := make([]interface{}, 0, len(items))
		for _, item := range items {
			d, err := decodeTaggedNode(item)
			if err != nil {
				return nil, err
			}
			out = append(out, d)
		}
		return out, nil
	case "dict":
		pairs, ok := v.([]interface{})
		if !ok {
			return nil, fmt.Errorf("malformed dict")
		}
		out := make(map[interface{}]interface{}, len(pairs))
		for _, pair := range pairs {
			p, ok := pair.([]interface{})
			if !ok || len(p) != 2 {
				return nil, fmt.Errorf("malformed dict")
			}
			k, err := decodeTaggedNode(p[0])
			if err != nil {
				return nil, err
			}
			if k == nil {
				return nil, fmt.Errorf("nil dict key")
			}
			item, err := decodeTaggedNode(p[1])
			if err != nil {
				return nil, err
			}
			out[k] = item
		}
		return out, nil
	}
	return nil, fmt.Errorf("unsupported value tag %q", tag)
}

// decodeTaggedNode decodes an already-unmarshaled tagged node (nested
// payloads arrive as map[string]interface{} with json.Number leaves).
func decodeTaggedNode(node interface{}) (interface{}, error) {
	data, err := json.Marshal(node)
	if err != nil {
		return nil, fmt.Errorf("malformed value")
	}
	return decodeTagged(data)
}

func toInt(v interface{}) (int64, error) {
	switch n := v.(type) {
	case json.Number:
		i, err := n.Int64()
		if err != nil {
			return 0, fmt.Errorf("malformed int")
		}
		return i, nil
	case float64:
		if n != math.Trunc(n) {
			return 0, fmt.Errorf("non-integer number")
		}
		return int64(n), nil
	}
	return 0, fmt.Errorf("malformed int")
}

func toFloat(v interface{}) (float64, error) {
	switch n := v.(type) {
	case json.Number:
		f, err := n.Float64()
		if err != nil {
			return 0, fmt.Errorf("malformed float")
		}
		return f, nil
	case float64:
		return n, nil
	}
	return 0, fmt.Errorf("malformed float")
}

// --- conversion to parameter types --------------------------------------

func convert(v interface{}, t reflect.Type) (reflect.Value, error) {
	if t.Kind() == reflect.Interface && t.NumMethod() == 0 {
		if v == nil {
			return reflect.Zero(t), nil
		}
		return reflect.ValueOf(v), nil
	}
	if v == nil {
		switch t.Kind() {
		case reflect.Slice, reflect.Map, reflect.Ptr, reflect.Interface:
			return reflect.Zero(t), nil
		}
		return reflect.Value{}, fmt.Errorf("cannot pass null to %s", t)
	}
	switch t.Kind() {
	case reflect.Bool:
		b, ok := v.(bool)
		if !ok {
			return reflect.Value{}, fmt.Errorf("expected bool, got %T", v)
		}
		return reflect.ValueOf(b), nil
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		n, err := toInt64(v)
		if err != nil {
			return reflect.Value{}, fmt.Errorf("expected integer, got %v", v)
		}
		rv := reflect.New(t).Elem()
		if rv.OverflowInt(n) {
			return reflect.Value{}, fmt.Errorf("integer out of range for %s", t)
		}
		rv.SetInt(n)
		return rv, nil
	case reflect.Uint, reflect.Uint8, reflect.Uint16, reflect.Uint32, reflect.Uint64, reflect.Uintptr:
		n, err := toInt64(v)
		if err != nil || n < 0 {
			return reflect.Value{}, fmt.Errorf("expected non-negative integer, got %v", v)
		}
		rv := reflect.New(t).Elem()
		if rv.OverflowUint(uint64(n)) {
			return reflect.Value{}, fmt.Errorf("integer out of range for %s", t)
		}
		rv.SetUint(uint64(n))
		return rv, nil
	case reflect.Float32, reflect.Float64:
		f, err := toFloat64(v)
		if err != nil {
			return reflect.Value{}, fmt.Errorf("expected float, got %v", v)
		}
		rv := reflect.New(t).Elem()
		rv.SetFloat(f)
		return rv, nil
	case reflect.String:
		s, ok := v.(string)
		if !ok {
			return reflect.Value{}, fmt.Errorf("expected string, got %T", v)
		}
		return reflect.ValueOf(s), nil
	case reflect.Slice:
		if t.Elem().Kind() == reflect.Uint8 {
			if b, ok := v.([]byte); ok {
				return reflect.ValueOf(b).Convert(t), nil
			}
			if s, ok := v.(string); ok {
				return reflect.ValueOf([]byte(s)).Convert(t), nil
			}
		}
		items, ok := v.([]interface{})
		if !ok {
			return reflect.Value{}, fmt.Errorf("expected list, got %T", v)
		}
		rv := reflect.MakeSlice(t, len(items), len(items))
		for i, item := range items {
			cv, err := convert(item, t.Elem())
			if err != nil {
				return reflect.Value{}, err
			}
			rv.Index(i).Set(cv)
		}
		return rv, nil
	case reflect.Array:
		items, ok := v.([]interface{})
		if !ok || len(items) != t.Len() {
			return reflect.Value{}, fmt.Errorf("expected %d-element array", t.Len())
		}
		rv := reflect.New(t).Elem()
		for i, item := range items {
			cv, err := convert(item, t.Elem())
			if err != nil {
				return reflect.Value{}, err
			}
			rv.Index(i).Set(cv)
		}
		return rv, nil
	case reflect.Map:
		m, ok := v.(map[interface{}]interface{})
		if !ok {
			return reflect.Value{}, fmt.Errorf("expected dict, got %T", v)
		}
		rv := reflect.MakeMapWithSize(t, len(m))
		for k, item := range m {
			ck, err := convert(k, t.Key())
			if err != nil {
				return reflect.Value{}, fmt.Errorf("bad dict key: %v", err)
			}
			cv, err := convert(item, t.Elem())
			if err != nil {
				return reflect.Value{}, err
			}
			rv.SetMapIndex(ck, cv)
		}
		return rv, nil
	}
	return reflect.Value{}, fmt.Errorf("unsupported parameter type %s", t)
}

func toInt64(v interface{}) (int64, error) {
	switch n := v.(type) {
	case int64:
		return n, nil
	case float64:
		if n != math.Trunc(n) {
			return 0, fmt.Errorf("non-integer number")
		}
		return int64(n), nil
	case json.Number:
		return n.Int64()
	case bool:
		return 0, fmt.Errorf("expected integer, got bool")
	}
	return 0, fmt.Errorf("expected integer, got %T", v)
}

func toFloat64(v interface{}) (float64, error) {
	switch n := v.(type) {
	case float64:
		return n, nil
	case int64:
		return float64(n), nil
	case json.Number:
		return n.Float64()
	}
	return 0, fmt.Errorf("expected float, got %T", v)
}

// --- result encoding -----------------------------------------------------

// maxEncodeDepth mirrors literals.MAX_ENCODE_DEPTH: cyclic or absurdly
// deep results must become a per-case worker error, never a stack
// overflow that kills the whole test binary.
const maxEncodeDepth = 100

func encodeValue(rv reflect.Value, depth int) (interface{}, error) {
	if depth > maxEncodeDepth {
		return nil, fmt.Errorf("result is too deeply nested")
	}
	if !rv.IsValid() {
		return map[string]interface{}{"t": "none", "v": nil}, nil
	}
	if rv.Kind() == reflect.Interface || rv.Kind() == reflect.Ptr {
		if rv.IsNil() {
			return map[string]interface{}{"t": "none", "v": nil}, nil
		}
		rv = rv.Elem()
	}
	tagged, err := encodeScalar(rv, depth)
	if err != nil {
		return nil, err
	}
	return tagged, nil
}

func tagged(tag string, v interface{}) map[string]interface{} {
	return map[string]interface{}{"t": tag, "v": v}
}

func encodeScalar(rv reflect.Value, depth int) (interface{}, error) {
	switch rv.Kind() {
	case reflect.Bool:
		return tagged("bool", rv.Bool()), nil
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		return tagged("int", rv.Int()), nil
	case reflect.Uint, reflect.Uint8, reflect.Uint16, reflect.Uint32, reflect.Uint64, reflect.Uintptr:
		u := rv.Uint()
		if u > math.MaxInt64 {
			return nil, fmt.Errorf("uint result out of range")
		}
		return tagged("int", int64(u)), nil
	case reflect.Float32, reflect.Float64:
		f := rv.Float()
		if math.IsNaN(f) || math.IsInf(f, 0) {
			return nil, fmt.Errorf("non-finite float result")
		}
		return tagged("float", f), nil
	case reflect.String:
		return tagged("str", rv.String()), nil
	case reflect.Slice:
		if rv.Type().Elem().Kind() == reflect.Uint8 {
			return tagged("bytes", base64.StdEncoding.EncodeToString(rv.Bytes())), nil
		}
		items := make([]interface{}, 0, rv.Len())
		for i := 0; i < rv.Len(); i++ {
			enc, err := encodeValue(rv.Index(i), depth+1)
			if err != nil {
				return nil, err
			}
			items = append(items, enc)
		}
		return tagged("list", items), nil
	case reflect.Array:
		items := make([]interface{}, 0, rv.Len())
		for i := 0; i < rv.Len(); i++ {
			enc, err := encodeValue(rv.Index(i), depth+1)
			if err != nil {
				return nil, err
			}
			items = append(items, enc)
		}
		return tagged("list", items), nil
	case reflect.Map:
		if rv.IsNil() {
			return tagged("dict", []interface{}{}), nil
		}
		type pair struct {
			k interface{}
			v interface{}
			s string
		}
		pairs := []pair{}
		iter := rv.MapRange()
		for iter.Next() {
			kenc, err := encodeValue(iter.Key(), depth+1)
			if err != nil {
				return nil, fmt.Errorf("unsupported map key: %v", err)
			}
			venc, err := encodeValue(iter.Value(), depth+1)
			if err != nil {
				return nil, err
			}
			ks, _ := json.Marshal(kenc)
			pairs = append(pairs, pair{k: kenc, v: venc, s: string(ks)})
		}
		// Match literals.encode_result's canonical ordering so
		// encoded_equal comparisons are order-insensitive.
		sort.Slice(pairs, func(i, j int) bool { return pairs[i].s < pairs[j].s })
		items := make([]interface{}, 0, len(pairs))
		for _, p := range pairs {
			items = append(items, []interface{}{p.k, p.v})
		}
		return tagged("dict", items), nil
	}
	return nil, fmt.Errorf("unsupported result type %s", rv.Type())
}
