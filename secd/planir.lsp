; Plan IR checker (Algebraic Agent idea, LispM blog
; 2026-12-27) rewritten for the SECD language: monitor
; (save planir) then (run planir).  Standalone program
; (define sequence + body); the host appends *eof*.
; A plan is plain S-expression data; nothing here
; executes it.  The checker walks the AST, computes
; the effect row (a set of effect symbols), and tests
; it against a policy before any execution could run.
; Symbols are character-code lists on this machine, so
; symbol equality is sym=? (list equality), not =.
; Helpers sym=?/member?/union-add/putsym follow gps1.lsp.
; GPS correspondence: a GPS operator's preconds are
; its read set and its add/del lists are its write
; set; achieve searches for an ordering that respects
; those dependencies.  A Plan IR step makes the same
; sets explicit per node, and seq/par is the ordering
; itself, so the checker can verify or rewrite the
; schedule instead of searching for one.  Eliza rules
; would enter as steps whose read set is the matched
; pattern variables; not implemented here.
(define (sym=? a b)
  (if (null? a) (if (null? b) 1 0)
  (if (null? b) 0
  (if (= (car a) (car b)) (sym=? (cdr a) (cdr b)) 0))))
(define (member? x xs)
  (if (null? xs) 0
  (if (= (sym=? x (car xs)) 1) 1 (member? x (cdr xs)))))
(define (union-add xs ys)
  (if (null? ys) xs
  (if (= (member? (car ys) xs) 1) (union-add xs (cdr ys))
      (union-add (cons (car ys) xs) (cdr ys)))))
(define (putsym s)
  (if (null? s) 0
  (let ((u (putchar (car s)))) (putsym (cdr s)))))
(define (putsyms xs)
  (if (null? xs) 0
  (let ((u (putsym (car xs))))
  (let ((u2 (putchar 32))) (putsyms (cdr xs))))))
(define (putlabel s)
  (let ((u (putsym s))) (putchar 32)))
(define (putdigit n) (putchar (+ 48 n)))
; Operator table: (name effect law...).  read is
; idempotent and cacheable, which is what licenses
; the duplicate-read rewrite below.  seq/par are
; pure combinators (effect none, children carry the
; real effects).  An operator missing from the table
; gets effect unknown, forbidden under every policy.
(define OPTABLE
  (quote ((read read-fs idempotent cacheable)
          (write write-fs)
          (print io)
          (eval eval)
          (seq none)
          (par none))))
(define (op-entry op table)
  (if (null? table) (quote ())
  (if (= (sym=? op (car (car table))) 1) (car table)
      (op-entry op (cdr table)))))
(define (op-effect op)
  (let ((e (op-entry op OPTABLE)))
  (if (null? e) (quote unknown) (car (cdr e)))))
(define (cacheable? op)
  (let ((e (op-entry op OPTABLE)))
  (if (null? e) 0 (member? (quote cacheable) (cdr (cdr e))))))
(define (combinator? op)
  (if (= (sym=? op (quote seq)) 1) 1
  (if (= (sym=? op (quote par)) 1) 1 0)))
; Effect row of a whole plan: union over the AST.
(define (effect-row plan)
  (if (= (combinator? (car plan)) 1)
      (row-children (cdr plan))
      (cons (op-effect (car plan)) (quote ()))))
(define (row-children xs)
  (if (null? xs) (quote ())
      (union-add (effect-row (car xs))
                 (row-children (cdr xs)))))
; Policies.  read-only forbids write-fs and eval.
; staged allows write-fs (stage-plan turns those
; nodes into patches) but still forbids eval.
; unknown is forbidden under both.
(define (effect-forbidden? e policy)
  (if (= (sym=? e (quote unknown)) 1) 1
  (if (= (sym=? e (quote eval)) 1) 1
  (if (= (sym=? policy (quote read-only)) 1)
      (sym=? e (quote write-fs))
      0))))
(define (any-forbidden? row policy)
  (if (null? row) 0
  (if (= (effect-forbidden? (car row) policy) 1) 1
      (any-forbidden? (cdr row) policy))))
; 1 = plan may run under policy, 0 = rejected before
; any execution.  The plan itself is never executed.
(define (check-plan plan policy)
  (if (= (any-forbidden? (effect-row plan) policy) 1) 0 1))
; Staging rewrite: every write node becomes a patch
; node (same arguments), recursively through seq/par.
(define (stage-plan plan)
  (if (= (combinator? (car plan)) 1)
      (cons (car plan) (stage-children (cdr plan)))
  (if (= (sym=? (car plan) (quote write)) 1)
      (cons (quote patch) (cdr plan))
      plan)))
(define (stage-children xs)
  (if (null? xs) (quote ())
      (cons (stage-plan (car xs))
            (stage-children (cdr xs)))))
; Duplicate elimination: within one seq/par, a later
; cacheable node with the same argument as an earlier
; one is dropped (read is idempotent + cacheable).
(define (dedup-plan plan)
  (if (= (combinator? (car plan)) 1)
      (cons (car plan)
            (dedup-children (cdr plan) (quote ())))
      plan))
(define (dedup-children xs seen)
  (if (null? xs) (quote ())
  (let ((child (dedup-plan (car xs))))
  (if (= (cacheable? (car child)) 1)
      (if (= (member? (car (cdr child)) seen) 1)
          (dedup-children (cdr xs) seen)
          (cons child
                (dedup-children (cdr xs)
                                (cons (car (cdr child)) seen))))
      (cons child (dedup-children (cdr xs) seen))))))

; Parallelization rewrite.  Dependency sets per node:
; reads-of = targets of read nodes, writes-of =
; targets of write nodes (print/eval count as writing
; their own name, conservatively).  Two nodes are
; independent when neither write set meets the other's
; read or write set.  Within a seq, a run of
; consecutive mutually independent read/write leaf
; nodes of length >= 2 is lifted into one par node:
; independent writes (different targets, no read/write
; overlap) and read+write mixes lift together, while
; same-target write/write and read/write pairs are
; dependent and break the run.  print/eval/par/seq
; nodes also break the run, so nothing is ever moved
; across a print or eval.  Before and after lifting,
; flatten-plan splices nested seq children into their
; parent seq and collapses a one-child seq to that
; child (so an all-read seq becomes a bare par).
(define (append2 xs ys)
  (if (null? xs) ys
      (cons (car xs) (append2 (cdr xs) ys))))
(define (length1 xs)
  (if (null? xs) 0 (+ 1 (length1 (cdr xs)))))
(define (list1 x) (cons x (quote ())))
(define (node-target plan) (car (cdr plan)))
(define (reads-of plan)
  (if (= (combinator? (car plan)) 1)
      (reads-children (cdr plan))
  (if (= (sym=? (car plan) (quote read)) 1)
      (list1 (node-target plan))
      (quote ()))))
(define (reads-children xs)
  (if (null? xs) (quote ())
      (union-add (reads-of (car xs))
                 (reads-children (cdr xs)))))
(define (writes-of plan)
  (if (= (combinator? (car plan)) 1)
      (writes-children (cdr plan))
  (if (= (sym=? (car plan) (quote read)) 1)
      (quote ())
      (list1 (node-target plan)))))
(define (writes-children xs)
  (if (null? xs) (quote ())
      (union-add (writes-of (car xs))
                 (writes-children (cdr xs)))))
(define (intersects? xs ys)
  (if (null? xs) 0
  (if (= (member? (car xs) ys) 1) 1
      (intersects? (cdr xs) ys))))
(define (independent? a b)
  (if (= (intersects? (writes-of a)
                      (append2 (reads-of b)
                               (writes-of b))) 1)
      0
      (if (= (intersects? (writes-of b)
                          (append2 (reads-of a)
                                   (writes-of a))) 1)
          0 1)))
(define (liftable? plan)
  (if (= (sym=? (car plan) (quote read)) 1) 1
      (sym=? (car plan) (quote write))))
(define (run-independent? child run)
  (if (null? run) 1
  (if (= (independent? child (car run)) 1)
      (run-independent? child (cdr run))
      0)))
(define (flush-run run)
  (if (null? run) (quote ())
  (if (= (length1 run) 1) run
      (list1 (cons (quote par) run)))))
; Seq flattening: nested seq children are spliced
; into the parent seq (recursively, also inside par),
; and a seq with exactly one child collapses to that
; child.  An empty seq stays (seq); par nodes keep
; their shape, only their children are flattened.
(define (seq-node? plan)
  (sym=? (car plan) (quote seq)))
(define (flatten-plan plan)
  (if (= (seq-node? plan) 1)
      (let ((kids (flatten-seq-children (cdr plan))))
      (if (= (length1 kids) 1) (car kids)
          (cons (quote seq) kids)))
  (if (= (sym=? (car plan) (quote par)) 1)
      (cons (quote par) (flatten-children (cdr plan)))
      plan)))
(define (flatten-children xs)
  (if (null? xs) (quote ())
      (cons (flatten-plan (car xs))
            (flatten-children (cdr xs)))))
(define (flatten-seq-children xs)
  (if (null? xs) (quote ())
  (let ((child (flatten-plan (car xs))))
  (if (= (seq-node? child) 1)
      (append2 (cdr child)
               (flatten-seq-children (cdr xs)))
      (cons child
            (flatten-seq-children (cdr xs)))))))
(define (par-lift plan)
  (if (= (sym=? (car plan) (quote seq)) 1)
      (cons (quote seq)
            (par-seq-children (cdr plan)
                              (quote ()) (quote ())))
  (if (= (sym=? (car plan) (quote par)) 1)
      (cons (quote par) (par-children (cdr plan)))
      plan)))
(define (par-children xs)
  (if (null? xs) (quote ())
      (cons (par-lift (car xs))
            (par-children (cdr xs)))))
(define (par-seq-children xs run acc)
  (if (null? xs) (append2 acc (flush-run run))
  (let ((child (par-lift (car xs))))
  (if (= (liftable? child) 1)
      (if (= (run-independent? child run) 1)
          (par-seq-children (cdr xs)
                            (append2 run (list1 child))
                            acc)
          (par-seq-children
            (cdr xs) (list1 child)
            (append2 acc (flush-run run))))
      (par-seq-children
        (cdr xs) (quote ())
        (append2 acc
                 (append2 (flush-run run)
                          (list1 child))))))))
; Full rewrite: flatten first so reads/writes split
; by a nested seq become consecutive and can lift
; together, lift, then flatten again so a seq left
; holding a single par (or single node) collapses.
(define (par-plan plan)
  (flatten-plan (par-lift (flatten-plan plan))))
(define (count-op plan op)
  (if (= (combinator? (car plan)) 1)
      (+ (sym=? (car plan) op)
         (count-children (cdr plan) op))
      (sym=? (car plan) op)))
(define (count-children xs op)
  (if (null? xs) 0
      (+ (count-op (car xs) op)
         (count-children (cdr xs) op))))
; Print a plan as an S-expression.  A symbol is a list
; whose car is a character code (an atom); a plan node
; is a list whose car is a symbol (a list).
(define (putplan plan)
  (if (null? plan)
      (let ((u (putchar 40))) (putchar 41))
  (if (atom? (car plan)) (putsym plan)
  (let ((u (putchar 40)))
  (let ((u2 (putchildren plan)))
  (putchar 41))))))
(define (putchildren xs)
  (if (null? xs) 0
  (let ((u (putplan (car xs))))
  (if (null? (cdr xs)) 0
  (let ((u2 (putchar 32))) (putchildren (cdr xs)))))))
; Demo plans.  File names are symbols, as on the card.
(define PLAN1
  (quote (seq (par (read GPS1) (read ELIZA))
              (write OUT RESULT))))
(define PLAN-READ
  (quote (seq (read GPS1) (print DONE))))
(define PLAN3
  (quote (seq (read GPS1) (read GPS1)
              (read ELIZA) (print DONE))))
(define PLAN-PAR-A
  (quote (seq (read GPS1) (read ELIZA)
              (read STUDENT))))
(define PLAN-PAR-B
  (quote (seq (read GPS1) (write OUT RESULT)
              (read ELIZA))))
(define PLAN-PAR-C
  (quote (seq (read OUT) (write OUT RESULT)
              (read OUT))))
(define PLAN-FLAT
  (quote (seq (seq (read GPS1))
              (seq (read ELIZA) (print DONE)))))
(define PLAN-PAR-W
  (quote (seq (write OUT RESULT)
              (write LOG DONE))))
(define PLAN-PAR-WW
  (quote (seq (write OUT A) (write OUT B))))
(define PLAN-PAR-MIX
  (quote (seq (write OUT RESULT) (read GPS1)
              (print DONE))))
(let ((row (effect-row PLAN1)))
(let ((u (putlabel (quote row))))
(let ((u2 (putsyms row)))
(let ((u3 (putchar 10)))
(let ((ro (check-plan PLAN1 (quote read-only))))
(let ((u4 (putlabel (quote read-only))))
(let ((u5 (putsym (if (= ro 1) (quote accept) (quote reject)))))
(let ((u6 (putchar 10)))
(let ((ro2 (check-plan PLAN-READ (quote read-only))))
(let ((u7 (putlabel (quote read-only-read))))
(let ((u8 (putsym (if (= ro2 1) (quote accept) (quote reject)))))
(let ((u9 (putchar 10)))
(let ((staged (stage-plan PLAN1)))
(let ((u10 (putlabel (quote staged))))
(let ((u11 (putplan staged)))
(let ((u12 (putchar 10)))
(let ((u13 (putlabel (quote patches))))
(let ((u14 (putdigit (count-op staged (quote patch)))))
(let ((u15 (putchar 32)))
(let ((u16 (putlabel (quote writes))))
(let ((u17 (putdigit (count-op staged (quote write)))))
(let ((u18 (putchar 10)))
(let ((st (check-plan PLAN1 (quote staged))))
(let ((u19 (putlabel (quote staged-check))))
(let ((u20 (putsym (if (= st 1) (quote accept) (quote reject)))))
(let ((u21 (putchar 10)))
(let ((deduped (dedup-plan PLAN3)))
(let ((u22 (putlabel (quote before))))
(let ((u23 (putplan PLAN3)))
(let ((u24 (putchar 10)))
(let ((u25 (putlabel (quote after))))
(let ((u26 (putplan deduped)))
(let ((u27 (putchar 10)))
(let ((u28 (putlabel (quote reads))))
(let ((u29 (putdigit (count-op PLAN3 (quote read)))))
(let ((u30 (putchar 45)))
(let ((u31 (putchar 62)))
(let ((u32 (putdigit (count-op deduped (quote read)))))
(let ((u33 (putchar 10)))
(let ((ev (check-plan (quote (seq (eval FOO)))
                      (quote staged))))
(let ((u34 (putlabel (quote staged-eval))))
(let ((u35 (putsym (if (= ev 1) (quote accept) (quote reject)))))
(let ((u36 (putchar 10)))
(let ((unk (check-plan (quote (seq (frobnicate X)))
                       (quote staged))))
(let ((u37 (putlabel (quote staged-unknown))))
(let ((u38 (putsym (if (= unk 1) (quote accept) (quote reject)))))
(let ((u39 (putchar 10)))
(let ((para (par-plan PLAN-PAR-A)))
(let ((u40 (putlabel (quote par-a))))
(let ((u41 (putplan para)))
(let ((u42 (putchar 10)))
(let ((parb (par-plan PLAN-PAR-B)))
(let ((u43 (putlabel (quote par-b))))
(let ((u44 (putplan parb)))
(let ((u45 (putchar 10)))
(let ((parc (par-plan PLAN-PAR-C)))
(let ((u46 (putlabel (quote par-c))))
(let ((u47 (putplan parc)))
(let ((u48 (putchar 10)))
(let ((pard (par-plan (dedup-plan PLAN3))))
(let ((u49 (putlabel (quote par-dedup))))
(let ((u50 (putplan pard)))
(let ((u51 (putchar 10)))
(let ((flata (flatten-plan PLAN-FLAT)))
(let ((u55 (putlabel (quote flat-a))))
(let ((u56 (putplan flata)))
(let ((u57 (putchar 10)))
(let ((parw (par-plan PLAN-PAR-W)))
(let ((u58 (putlabel (quote par-w))))
(let ((u59 (putplan parw)))
(let ((u60 (putchar 10)))
(let ((parww (par-plan PLAN-PAR-WW)))
(let ((u61 (putlabel (quote par-ww))))
(let ((u62 (putplan parww)))
(let ((u63 (putchar 10)))
(let ((parmix (par-plan PLAN-PAR-MIX)))
(let ((u64 (putlabel (quote par-mix))))
(let ((u65 (putplan parmix)))
(let ((u66 (putchar 10)))
(let ((u52 (putlabel (quote par-check))))
(let ((u53 (putsym
  (if (= (check-plan PLAN-PAR-B (quote read-only))
         (check-plan parb (quote read-only)))
  (if (= (check-plan PLAN-PAR-C (quote staged))
         (check-plan parc (quote staged)))
  (if (= (count-op (stage-plan parb) (quote patch))
         (count-op (stage-plan PLAN-PAR-B)
                   (quote patch)))
      (quote same) (quote diff)) (quote diff))
  (quote diff)))))
(let ((u54 (putchar 10)))
; 1 only if: read-only rejects PLAN1, accepts the
; read plan, staged accepts PLAN1 with exactly one
; patch and no write left, dedup folds 3 reads to 2,
; staged still rejects eval and unknown operators,
; par lifting/flattening counts match the demo cases
; (bare par for all-read, independent writes lift,
; same-target writes do not), and checker conclusions
; are unchanged by the rewrite.
(if (= ev 0)
(if (= unk 0)
(if (= ro 0)
(if (= ro2 1)
(if (= st 1)
(if (= (count-op staged (quote patch)) 1)
(if (= (count-op staged (quote write)) 0)
(if (= (count-op PLAN3 (quote read)) 3)
(if (= (count-op deduped (quote read)) 2)
(if (= (count-op para (quote par)) 1)
(if (= (count-op para (quote read)) 3)
(if (= (count-op parb (quote par)) 1)
(if (= (count-op parc (quote par)) 0)
(if (= (count-op pard (quote par)) 1)
(if (= (count-op pard (quote read)) 2)
(if (= (check-plan PLAN-PAR-B (quote read-only))
       (check-plan parb (quote read-only)))
(if (= (check-plan PLAN-PAR-C (quote staged))
       (check-plan parc (quote staged)))
(if (= (count-op (stage-plan parb) (quote patch))
       (count-op (stage-plan PLAN-PAR-B)
                 (quote patch)))
(if (= (count-op flata (quote par)) 0)
(if (= (count-op flata (quote read)) 2)
(if (= (count-op parw (quote par)) 1)
(if (= (count-op parw (quote write)) 2)
(if (= (count-op parww (quote par)) 0)
(if (= (count-op parmix (quote par)) 1)
(if (= (sym=? (car para) (quote par)) 1)
    1 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0) 0)))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))))
