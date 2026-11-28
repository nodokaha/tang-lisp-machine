; N83.LSP - file-name conversion in pure Lisp (no prim needed).
; A single symbol like SYS.LSP cannot be taken apart from
; Lisp, but a name spelled as a list of character symbols can:
; find each symbol's position in an alphabet list with eq?,
; then add the base code.  Digits arrive as numbers and sit in
; their own list.  Usage with CAT.LSP:
; (cat2 (quote (S Y S)) (quote (L S P))) prints SYS.LSP;
; (cat2 (quote (S D W 1)) (quote (L S P))) prints SDW1.LSP.
; Unknown characters become spaces.
(define n83az (quote (A B C D E F G H I J K L M N O P Q R S T
U V W X Y Z)))
(define n83az2 (quote (a b c d e f g h i j k l m n o p q r s t
u v w x y z)))
(define n83dg (quote (0 1 2 3 4 5 6 7 8 9)))
(define(n83ix x l i)(if(null? l)(- 0 1)(if(eq? x(car l))i
(n83ix x(cdr l)(+ i 1)))))
(define(n83lk x)(let((i(n83ix x n83az 0)))(if(> i(- 0 1))
(+ 65 i)(let((j(n83ix x n83az2 0)))(if(> j(- 0 1))(+ 65 j)
(let((k(n83ix x n83dg 0)))(if(> k(- 0 1))(+ 48 k)
(if(eq? x(quote -))45(if(eq? x(quote _))95 32)))))))))
(define(n83mp l)(if(null? l)()(cons(n83lk(car l))
(n83mp(cdr l)))))
(define(n83pd l n)(if(< n 1)()(cons(if(null? l)32(car l))
(n83pd(if(null? l)()(cdr l))(- n 1)))))
(define(n83ap a b)(if(null? a)b(cons(car a)(n83ap(cdr a)b))))
(define(n83 b e)(n83ap(n83pd(n83mp b)8)(n83pd(n83mp e)3)))
(define(cat2 b e)(cat(n83 b e)))
