#lang racket

;; In-sandbox worker for Racket submissions (ADR 0092). Invoked by
;; cornmark_runner.racket_harness as::
;;
;;     racket worker.rkt probe   # stdin: {"module","names","nonce"}
;;     racket worker.rkt call    # stdin: {"module","name","arguments","nonce"}
;;     racket worker.rkt unit    # stdin: {"module","nonce"}
;;
;; Every mode answers on stdout with a single nonce-tagged marker line
;; (``__CORNMARK_RESULT__ <nonce> <json>``) so student prints cannot
;; forge results — same protocol as the C/C++/Java/CPython workers.
;;
;; Value mapping (documented in ADR 0092): the Python control plane
;; sends arguments already encoded with the shared tagged-JSON literal
;; format (cornmark_runner.literals). This worker decodes them to
;; Racket-native values and encodes results back to the same format.

(require json
         racket/port
         racket/set
         net/base64
         rackunit)

(define RESULT-MARKER "__CORNMARK_RESULT__ ")
(define MAX-SPEC-BYTES (* 33 1024 1024))

;; ------------------------------------------------------------------
;; JSON plumbing

(define (read-spec)
  (define raw (port->bytes (current-input-port)))
  (when (> (bytes-length raw) MAX-SPEC-BYTES)
    (emit-plain "SpecTooLarge" "worker spec too large" #f)
    (exit 2))
  (string->jsexpr (bytes->string/utf-8 raw)))

(define (jstr j key fallback)
  (define v (hash-ref j (string->symbol key) #f))
  (if (string? v) v fallback))

(define (jlist j key)
  (define v (hash-ref j (string->symbol key) '()))
  (if (list? v) v '()))

(define (emit nonce payload)
  (displayln
   (string-append RESULT-MARKER (or nonce "") " "
                  (jsexpr->string payload)))
  (flush-output))

(define (emit-plain err-type message nonce)
  (emit nonce
        (hash 'ok #f
              'error (hash 'type err-type
                           'message (substring (or message "") 0
                                               (min 2000 (string-length (or message ""))))))))

(define (emit-error err-type message nonce)
  (emit-plain err-type message nonce)
  (exit 1))

(define (exn-type e)
  (cond [(exn:fail:contract? e) "ContractError"]
        [(exn:fail:syntax? e) "SyntaxError"]
        [(exn:fail:filesystem? e) "IOError"]
        [else "Error"]))

;; ------------------------------------------------------------------
;; Tagged-literal decoding (tagged doc -> Racket value)

(define (decode-tagged node)
  (unless (and (hash? node) (string? (hash-ref node 't #f)))
    (error 'decode-tagged "malformed tagged value"))
  (define t (hash-ref node 't))
  (define v (hash-ref node 'v 'null))
  (case t
    [("none") '()]
    [("bool") (if v #t #f)]
    [("int")
     (cond [(integer? v) (if (exact? v) v (inexact->exact v))]
           [(real? v) (inexact->exact (exact->inexact v))]
           [else (error 'decode-tagged "malformed int payload")])]
    [("float")
     (cond [(real? v) (if (inexact? v) v (exact->inexact v))]
           [else (error 'decode-tagged "malformed float payload")])]
    [("str") (if (string? v) v (error 'decode-tagged "malformed str payload"))]
    [("bytes")
     (if (string? v)
         (base64-decode (string->bytes/utf-8 v))
         (error 'decode-tagged "malformed bytes payload"))]
    [("complex")
     ;; The tag payload is already Python's repr string; parse it back
     ;; into a Racket complex so round-trips stay faithful.
     (parse-python-complex v)]
    [("list") (map decode-tagged (if (list? v) v '()))]
    [("tuple") (list->vector (map decode-tagged (if (list? v) v '())))]
    [("set") (list->set (map decode-tagged (if (list? v) v '())))]
    [("dict")
     ;; JSON objects decode to immutable hashes — Racket's native
     ;; dictionary. (An alist cannot round-trip: ``(cons k v)`` with a
     ;; list ``v`` degenerates into a plain longer list, so a nested
     ;; dict echoed back would encode as "list", not "dict".)
     (make-immutable-hash
      (for/list ([pair (in-list (if (list? v) v '()))])
        (if (and (list? pair) (= 2 (length pair)))
            (cons (decode-tagged (first pair)) (decode-tagged (second pair)))
            (error 'decode-tagged "malformed dict payload"))))]
    [else (error 'decode-tagged "unknown tag ~a" t)]))

(define (parse-python-complex s)
  ;; Accepts "(a+bj)", "a+bj", "bj", "-bj" style reprs. The real/imag
  ;; separator is the last '+'/'-' that is NOT an exponent sign — a
  ;; sign immediately preceded by 'e'/'E' belongs to a mantissa like
  ;; "1e-05" or "2e+06", never to the real/imaginary boundary (a real
  ;; part can never end in 'e').
  (define str
    (cond [(and (string? s) (regexp-match? #rx"^\\(.*\\)$" s))
           (substring s 1 (sub1 (string-length s)))]
          [(string? s) s]
          [else (error 'decode-tagged "malformed complex payload")]))
  (define n (string-length str))
  (unless (and (> n 0) (char=? (string-ref str (sub1 n)) #\j))
    (error 'decode-tagged "malformed complex payload"))
  (define body (substring str 0 (sub1 n)))
  ;; Scanning right-to-left, the first non-exponent sign is the
  ;; separator (it is the last such sign in the string).
  (define idx
    (let loop ([i (sub1 (string-length body))])
      (cond [(< i 0) #f]
            [(and (memv (string-ref body i) '(#\+ #\-))
                  (or (= i 0)
                      (let ([p (string-ref body (sub1 i))])
                        (and (not (char=? p #\e)) (not (char=? p #\E))))))
             i]
            [else (loop (sub1 i))])))
  (define-values (re-str im-str)
    (cond
      [(not idx) (values "0" body)]
      [else (values (substring body 0 idx) (substring body idx))]))
  (define re (string->number (if (zero? (string-length re-str)) "0" re-str)))
  (define im (string->number (if (zero? (string-length im-str)) "0" im-str)))
  (unless (and (real? re) (real? im))
    (error 'decode-tagged "malformed complex payload"))
  (make-rectangular re im))

;; ------------------------------------------------------------------
;; Tagged-literal encoding (Racket value -> tagged doc)

(define (encode-tagged v)
  (cond
    [(eq? v #f) (hash 't "bool" 'v #f)]
    [(eq? v #t) (hash 't "bool" 'v #t)]
    [(null? v) (hash 't "none" 'v 'null)]
    [(exact-integer? v) (hash 't "int" 'v v)]
    [(real? v) (hash 't "float" 'v (if (inexact? v) v (exact->inexact v)))]
    [(string? v) (hash 't "str" 'v v)]
    [(bytes? v) (hash 't "bytes" 'v (bytes->string/utf-8 (base64-encode v)))]
    [(complex? v) (hash 't "complex" 'v (python-complex-repr v))]
    [(hash? v)
     (hash 't "dict"
           'v (for/list ([(k val) (in-hash v)])
                 (list (encode-tagged k) (encode-tagged val))))]
    [(vector? v)
     (hash 't "tuple" 'v (map encode-tagged (vector->list v)))]
    [(set? v)
     (hash 't "set" 'v (for/list ([e (in-set v)]) (encode-tagged e)))]
    [(list? v)
     (hash 't "list" 'v (map encode-tagged v))]
    [(pair? v)
     ;; Improper pair: no faithful tagged encoding exists; emit a
     ;; two-element list as the closest literal-safe approximation.
     (hash 't "list" 'v (list (encode-tagged (car v)) (encode-tagged (cdr v))))]
    [else (error 'encode-tagged "unsupported result type ~a" (if (struct? v) 'struct 'opaque))]))

(define (python-num-str x)
  (cond [(exact-integer? x) (number->string x)]
        [(real? x) (number->string (exact->inexact x))]
        [else (number->string x)]))

(define (python-complex-repr z)
  (define re (real-part z))
  (define im (imag-part z))
  (string-append "("
                 (python-num-str re)
                 (if (>= im 0) "+" "")
                 (python-num-str (abs im))
                 "j)"))

;; ------------------------------------------------------------------
;; Module loading and binding lookup

(define (module-path-for file)
  `(file ,file))

(define (load-module! file)
  (define mp (module-path-for file))
  (dynamic-require mp #f)
  mp)

(define unbound-sentinel (gensym 'unbound))

(define (lookup-binding mp name)
  ;; module->namespace exposes the module's full top-level environment,
  ;; including bindings it does not provide — required for the common
  ;; single-file submission with no `provide` form.
  (define ns (module->namespace mp))
  (define sym (string->symbol name))
  (define v (namespace-variable-value sym #t (lambda () unbound-sentinel) ns))
  (cond [(not (eq? v unbound-sentinel)) v]
        [else
         (with-handlers ([exn:fail? (lambda (_) unbound-sentinel)])
           (eval sym ns))]))

;; ------------------------------------------------------------------
;; probe: which of `names` is bound by `module`

(define (run-probe spec nonce)
  (define file (jstr spec "module" #f))
  (define names (jlist spec "names"))
  (define mp
    (with-handlers ([exn:fail? (lambda (e) (emit-error (exn-type e) (exn-message e) nonce))])
      (load-module! file)))
  (define bound
    (for/list ([n (in-list names)]
               #:when (and (string? n)
                           (let ([v (lookup-binding mp n)])
                             (not (eq? v unbound-sentinel)))))
      n))
  (emit nonce (hash 'ok #t 'bound bound))
  (exit 0))

;; ------------------------------------------------------------------
;; call: invoke one function and emit its tagged result

(define (run-call spec nonce)
  (define file (jstr spec "module" #f))
  (define name (jstr spec "name" #f))
  (define arg-docs (jlist spec "arguments"))
  (define mp
    (with-handlers ([exn:fail? (lambda (e) (emit-error (exn-type e) (exn-message e) nonce))])
      (load-module! file)))
  (define proc
    (with-handlers ([exn:fail? (lambda (e) (emit-error (exn-type e) (exn-message e) nonce))])
      (lookup-binding mp name)))
  (cond
    [(eq? proc unbound-sentinel)
     (emit-error "MissingFunction" (format "~a not found in ~a" name file) nonce)]
    [(not (procedure? proc))
     (emit-error "MissingFunction" (format "~a in ~a is not a procedure" name file) nonce)]
    [else
     (define args
       (with-handlers ([exn:fail? (lambda (e) (emit-error (exn-type e) (exn-message e) nonce))])
         (map decode-tagged arg-docs)))
     (define result
       (with-handlers ([exn:break? (lambda (e) (raise e))]
                       [exn:fail? (lambda (e) (emit-error (exn-type e) (exn-message e) nonce))])
         (apply proc args)))
     (define encoded
       (with-handlers ([exn:fail? (lambda (e) (emit-error (exn-type e) (exn-message e) nonce))])
         (encode-tagged result)))
     (emit nonce (hash 'ok #t 'result encoded))
     (exit 0)]))

;; ------------------------------------------------------------------
;; unit: run a rackunit test module, recording per-case outcomes
;;
;; Semantics mirror plain `require` of a rackunit test file:
;; `test`/`test-case`/`test-begin`/`test-*` forms and bare `check-*`
;; forms all execute during module instantiation. `test-suite` forms
;; are lazy values — they only run under `run-tests`, which nothing
;; here invokes (same as `raco test`-less require); documented in
;; ADR 0092.

(define unit-results '())
(define unit-name-counts (make-hash))

(define (clip-str s n)
  (if (and (string? s) (> (string-length s) n))
      (substring s 0 n)
      (or s "")))

(define (record-case! status detail base)
  (define key (or base "check"))
  (define n (hash-ref unit-name-counts key 0))
  (hash-set! unit-name-counts key (add1 n))
  (define name (if (zero? n) key (format "~a ~a" key (add1 n))))
  (set! unit-results
        (cons (hash 'name (clip-str name 200)
                    'status status
                    'detail (clip-str detail 500))
              unit-results)))

(define (check-info-val stack key)
  (for/first ([i (in-list stack)]
              #:when (and (check-info? i) (eq? (check-info-name i) key)))
    (check-info-value i)))

(define (check-detail e)
  (define stack (exn:test:check-stack e))
  (define nm (check-info-val stack 'name))
  (define msg (check-info-val stack 'message))
  (define params (check-info-val stack 'params))
  (define head (if nm (format "~a" nm) "check"))
  (define body
    (cond [(and (string? msg) (> (string-length msg) 0)) msg]
          [(pair? params) (format "~s" params)]
          [else ""]))
  (if (> (string-length body) 0)
      (string-append head ": " body)
      head))

;; rackunit provides ``current-check-around``/``current-test-case-around``
;; but NOT ``plain-check-around`` (it is private to rackunit's own
;; modules) and has no skip exception — define the pass-through locally;
;; it is exactly what rackunit's test-case machinery parameterizes
;; ``current-check-around`` to inside case bodies.
(define (plain-check-around thunk) (thunk))

(define (install-unit-listeners!)
  ;; Bare top-level checks go through current-check-around. Inside a
  ;; test-case/test-begin, run-test-case re-parameterizes this to
  ;; plain-check-around so failures propagate to the case boundary —
  ;; our case listener below records them once. rackunit has no skip
  ;; concept, so "skipped" is never produced here.
  (current-check-around
   (lambda (thunk)
     (parameterize ([current-check-around plain-check-around])
       (with-handlers
           ([exn:break? (lambda (e) (raise e))]
            [exn:test:check? (lambda (e)
                               (record-case! "failed"
                                             (check-detail e)
                                             (current-test-name))
                               (void))]
            [exn:fail? (lambda (e)
                         (record-case! "error" (exn-message e) (current-test-name))
                         (void))])
         (thunk)
         (record-case! "passed" "" (or (current-test-name) "check"))))))
  (current-test-case-around
   (lambda (thunk)
     (with-handlers
         ([exn:break? (lambda (e) (raise e))]
          [exn:test:check? (lambda (e)
                             (record-case! "failed"
                                           (check-detail e)
                                           (or (current-test-name) "test-case"))
                             (void))]
          [exn:fail? (lambda (e)
                       (record-case! "error" (exn-message e)
                                     (or (current-test-name) "test-case"))
                       (void))])
       (thunk)
       (record-case! "passed" "" (or (current-test-name) "test-case"))))))

(define (run-unit spec nonce)
  (define file (jstr spec "module" #f))
  (install-unit-listeners!)
  (with-handlers
      ([exn:break? (lambda (e) (raise e))]
       [exn:fail? (lambda (e)
                    (emit nonce (hash 'ok #f
                                      'error (hash 'type (exn-type e)
                                                    'message (clip-str (exn-message e) 2000))
                                      'cases (reverse unit-results)))
                    (exit 1))])
    (load-module! file))
  (define cases (reverse unit-results))
  (emit nonce (hash 'ok #t 'cases cases))
  (define all-pass?
    (and (pair? cases)
         (andmap (lambda (c) (memq (hash-ref c 'status) '("passed" "skipped")))
                 cases)))
  (exit (if all-pass? 0 1)))

;; ------------------------------------------------------------------

(define spec (read-spec))
(define nonce (let ([n (hash-ref spec 'nonce #f)]) (if (string? n) n "")))
(define cli-args (current-command-line-arguments))
(define mode
  (if (and (vector? cli-args) (> (vector-length cli-args) 0))
      (vector-ref cli-args 0)
      ""))

(case mode
  [("probe") (run-probe spec nonce)]
  [("call") (run-call spec nonce)]
  [("unit") (run-unit spec nonce)]
  [else (emit-error "BadSpec" (format "unknown worker mode ~a" mode) nonce)])
