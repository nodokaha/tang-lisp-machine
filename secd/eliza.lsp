; ELIZA (Norvig PAIP ch.5, eliza1.lisp, 168 lines)
; rewritten for the SECD language: monitor
; (save eliza) then (run eliza).  Standalone program
; (define sequence + body); the host appends *eof*.
; The original was fetched from github.com/norvig/
; paip-lisp lisp/eliza1.lisp on 2026-12-28; its
; seven rules are kept first, in order, lowercased
; (this machine reads words as character-code lists
; and the input reader below folds A-Z to a-z).
; Extra classic rules (i am, sorry, mother/father/
; family, computer, dream, my name is) and a
; catch-all fallback follow; PAIP itself returns
; nil when no rule matches.  random-elt becomes a
; deterministic rotation through the responses, so
; sim runs are reproducible.  PAIP reads a Lisp
; list; here one typed line is read with getchar
; and split into words (letters, digits, internal
; apostrophes; everything else separates), the
; prompt is printed with putchar, and bye/quit (or
; EOF in sim) ends the loop.  Symbols are
; character-code lists, so symbol equality is
; sym=? (list equality), not =.  Bindings are a
; list of (var value) pairs; fail is () and the
; initial bindings ((t t)) mirror PAIP no-bindings.
; No macros, strings, multiple values, defstruct,
; loop or format.
(define (sym=? a b)
  (if (null? a) (if (null? b) 1 0)
  (if (null? b) 0
  (if (= (car a) (car b)) (sym=? (cdr a) (cdr b)) 0))))
(define (append2 xs ys)
  (if (null? xs) ys
      (cons (car xs) (append2 (cdr xs) ys))))
(define (reverse2 xs acc)
  (if (null? xs) acc
      (reverse2 (cdr xs) (cons (car xs) acc))))
(define (length1 xs)
  (if (null? xs) 0 (+ 1 (length1 (cdr xs)))))
(define (nth1 n xs)
  (if (= n 0) (car xs) (nth1 (- n 1) (cdr xs))))
(define (putsym s)
  (if (null? s) 0
  (let ((u (putchar (car s)))) (putsym (cdr s)))))
(define (putwords xs)
  (if (null? xs) 0
  (let ((u (putsym (car xs))))
  (if (null? (cdr xs)) 0
  (let ((u2 (putchar 32))) (putwords (cdr xs)))))))
; A value is a word (list of codes), a list of
; words, or ().  value=? compares any of those.
(define (value=? a b)
  (if (null? a) (if (null? b) 1 0)
  (if (null? b) 0
  (if (atom? (car a))
      (if (atom? (car b))
          (if (= (car a) (car b))
              (value=? (cdr a) (cdr b)) 0)
          0)
      (if (atom? (car b)) 0
          (if (= (value=? (car a) (car b)) 1)
              (value=? (cdr a) (cdr b)) 0))))))
; Pattern variables: ?x is a single variable,
; ((?* ?x) . pat) is a segment pattern (PAIP).
(define (variable? pat)
  (if (null? pat) 0
  (if (atom? (car pat))
      (if (= (car pat) 63)
          (if (null? (cdr pat)) 0 1)
          0)
      0)))
(define (segment-pattern? pat)
  (if (null? pat) 0
  (if (null? (car pat)) 0
  (if (atom? (car pat)) 0
  (if (atom? (car (car pat))) 0
      (sym=? (car (car pat)) (quote ?*)))))))
(define (lookup-var var bindings)
  (if (null? bindings) (quote ())
  (if (= (sym=? var (car (car bindings))) 1)
      (car bindings)
      (lookup-var var (cdr bindings)))))
(define (match-variable var input bindings)
  (let ((binding (lookup-var var bindings)))
  (if (null? binding)
      (cons (cons var (cons input (quote ()))) bindings)
      (if (= (value=? input (car (cdr binding))) 1)
          bindings
          (quote ())))))
(define (pat-match pattern input bindings)
  (if (null? bindings) (quote ())
  (if (= (variable? pattern) 1)
      (match-variable pattern input bindings)
  (if (null? pattern)
      (if (null? input) bindings (quote ()))
  (if (atom? (car pattern))
      (if (null? input) (quote ())
      (if (atom? (car input))
          (if (= (sym=? pattern input) 1)
              bindings (quote ()))
          (quote ())))
  (if (= (segment-pattern? pattern) 1)
      (segment-match (car (cdr (car pattern)))
                     (cdr pattern) input bindings
                     (quote ()))
  (if (null? input) (quote ())
      (pat-match (cdr pattern) (cdr input)
                 (pat-match (car pattern) (car input)
                            bindings)))))))))
; Segment match with backtracking: try the rest of
; the pattern against the remaining input with the
; segment bound to the prefix consumed so far; on
; failure consume one more word and retry.  This
; is PAIP segment-match (second version) without
; position/subseq.
(define (segment-match var pat input bindings prefix)
  (if (null? pat)
      (match-variable var (append2 prefix input)
                      bindings)
  (let ((b2 (pat-match pat input
                       (match-variable var prefix
                                       bindings))))
  (if (null? b2)
      (if (null? input) (quote ())
          (segment-match var pat (cdr input) bindings
                         (append2 prefix
                                  (cons (car input)
                                        (quote ())))))
      b2))))
; switch-viewpoint: I/you/me/am swapped inside the
; bound values, as in PAIP.
(define (switch-word w)
  (if (= (sym=? w (quote i)) 1) (quote you)
  (if (= (sym=? w (quote you)) 1) (quote i)
  (if (= (sym=? w (quote me)) 1) (quote you)
  (if (= (sym=? w (quote am)) 1) (quote are) w)))))
(define (switch-value v)
  (if (null? v) (quote ())
  (if (atom? (car v)) (switch-word v)
      (switch-words v))))
(define (switch-words xs)
  (if (null? xs) (quote ())
      (cons (switch-word (car xs))
            (switch-words (cdr xs)))))
(define (switch-viewpoint bindings)
  (if (null? bindings) (quote ())
      (cons (cons (car (car bindings))
                  (cons (switch-value
                          (car (cdr (car bindings))))
                        (quote ())))
            (switch-viewpoint (cdr bindings)))))
; sublis + flatten: splice bound values into the
; response template.  A word value splices as one
; word, a list value as its words, () as nothing.
(define (value-words v)
  (if (null? v) (quote ())
  (if (atom? (car v)) (cons v (quote ())) v)))
(define (sublis-words response bindings)
  (if (null? response) (quote ())
  (if (= (variable? (car response)) 1)
      (let ((binding (lookup-var (car response)
                                 bindings)))
      (if (null? binding)
          (sublis-words (cdr response) bindings)
          (append2 (value-words (car (cdr binding)))
                   (sublis-words (cdr response)
                                 bindings))))
      (cons (car response)
            (sublis-words (cdr response) bindings)))))
; Deterministic rotation instead of random-elt.
(define COUNT (cons 0 (quote ())))
(define (pick responses)
  (let ((n (car COUNT)))
  (let ((len (length1 responses)))
  (let ((u (set-car! COUNT (+ n 1))))
       (nth1 (- n (* len (/ n len))) responses)))))
(define (rule-pattern rule) (car rule))
(define (rule-responses rule) (cdr rule))
(define (use-eliza-rules rules input)
  (if (null? rules) (quote ())
  (let ((result (pat-match (rule-pattern (car rules))
                           input
                           (quote ((t t))))))
  (if (null? result)
      (use-eliza-rules (cdr rules) input)
      (sublis-words
        (pick (rule-responses (car rules)))
        (switch-viewpoint result))))))
; Rule table as data: (pattern response...).
; The first seven are PAIP eliza1.lisp verbatim
; apart from case and the quotes around NO.
(define RULES
  (quote
   ((((?* ?x) hello (?* ?y))
     (how do you do. please state your problem.))
    (((?* ?x) i want (?* ?y))
     (what would it mean if you got ?y)
     (why do you want ?y)
     (suppose you got ?y soon))
    (((?* ?x) if (?* ?y))
     (do you really think its likely that ?y)
     (do you wish that ?y)
     (what do you think about ?y)
     (really-- if ?y))
    (((?* ?x) no (?* ?y))
     (why not?)
     (you are being a bit negative)
     (are you saying no just to be negative?))
    (((?* ?x) i was (?* ?y))
     (were you really?)
     (perhaps i already knew you were ?y)
     (why do you tell me you were ?y now?))
    (((?* ?x) i feel (?* ?y))
     (do you often feel ?y ?))
    (((?* ?x) i felt (?* ?y))
     (what other feelings do you have?))
    (((?* ?x) i am (?* ?y))
     (how long have you been ?y)
     (why do you say you are ?y))
    (((?* ?x) sorry (?* ?y))
     (please do not apologize)
     (apologies are not necessary))
    (((?* ?x) mother (?* ?y))
     (tell me more about your family)
     (how does your mother make you feel))
    (((?* ?x) father (?* ?y))
     (tell me more about your family)
     (how does your father make you feel))
    (((?* ?x) family (?* ?y))
     (tell me more about your family))
    (((?* ?x) computer (?* ?y))
     (do computers worry you)
     (what do you think about machines))
    (((?* ?x) dream (?* ?y))
     (what does that dream suggest to you)
     (do you dream often))
    (((?* ?x) my name is ?y)
     (nice to meet you ?y))
    (((?* ?x))
     (please go on)
     (tell me more about that)
     (i see. please continue)
     (how does that make you feel)))))
; Line reader: getchar until newline, split into
; words, fold A-Z.  EOF with nothing read acts as
; bye (sim only; hardware getchar waits).  cur is
; the current word reversed, words reversed.
(define (word-char? c)
  (if (< c 48) 0
  (if (< c 58) 1
  (if (< c 65) 0
  (if (< c 91) 1
  (if (< c 97) 0
  (if (< c 123) 1 0)))))))
(define (fold-case c)
  (if (< c 65) c
  (if (< c 91) (+ c 32) c)))
(define (flush-word cur words)
  (if (null? cur) words
      (cons (reverse2 cur (quote ())) words)))
(define (read-line cur words)
  (let ((c (getchar)))
  (if (= c -1)
      (let ((done (flush-word cur words)))
      (if (null? done) (quote (bye))
          (reverse2 done (quote ()))))
  (if (= c 10)
      (reverse2 (flush-word cur words) (quote ()))
  (if (= c 39)
      (if (null? cur) (read-line cur words)
          (read-line (cons c cur) words))
  (if (= (word-char? c) 1)
      (read-line (cons (fold-case c) cur) words)
      (read-line (quote ()) (flush-word cur words))))))))
(define (bye? words)
  (if (null? words) 0
  (if (null? (cdr words))
      (if (= (sym=? (car words) (quote bye)) 1) 1
          (sym=? (car words) (quote quit)))
      0)))
; Dialogue loop.  Returns the number of exchanges.
(define (eliza n)
  (let ((u (putsym (quote eliza>))))
  (let ((u2 (putchar 32)))
  (let ((words (read-line (quote ()) (quote ()))))
  (if (null? words) (eliza n)
  (if (= (bye? words) 1)
      (let ((u3 (putsym (quote goodbye))))
      (let ((u4 (putchar 10))) n))
      (let ((response (use-eliza-rules RULES words)))
      (let ((u5 (putwords response)))
      (let ((u6 (putchar 10)))
           (eliza (+ n 1)))))))))))
(eliza 0)
