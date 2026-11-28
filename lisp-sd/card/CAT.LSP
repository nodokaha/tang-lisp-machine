; CAT.LSP - print a card file's contents to the console.
; Needs the SDW driver resident (SDWALL2 typed in this
; session).  Usage: (cat (quote SYS.LSP)) -- the name83 prim
; (PROG43+) converts the symbol; the byte-list form
; (cat (quote (83 89 83 32 32 32 32 32 76 83 80))) also works.
(define(pc c)(if(=(logand(peek 33554436)2)0)(poke 33554432 c)(pc c)))
(define(pb2 i n)(if(= i n)t(begin(pc(bytes-ref buf i))(pb2(+ i 1)n))))
(define(cats l s left)(if(= s 0)t(if(< left 1)t(begin(rd l buf)
(pb2 0(if(> left 512)512 left))(cats(+ l 1)(- s 1)(- left 512))))))
(define(catb c left)(if(< left 1)t(begin(cats(clba c)spc left)
(catb(fg c)(- left(* spc 512))))))
(define(cat n)(begin(mnt)(let((hit(dscan(if(pair? n)n(name83 n)))))
(if(null? hit)()
(if(=(car hit)0)()(catb(car(cdr(cdr(cdr hit))))
(car(cdr(cdr(cdr(cdr hit)))))))))))
