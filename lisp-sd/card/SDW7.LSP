; SDW7.LSP - chunk receiver: file data arrives as Lisp forms.
; (recv-begin (quote (name bytes)) len) prepares the directory
; entry and cluster chain, (rc1 (quote (byte ...))) appends up
; to 48 bytes at a time, (recv-end) flushes the last block.
; No raw UART streaming, so no byte can be lost mid-transfer.
(define rb-n 0)
(define rb-cs ())
(define rb-cur ())
(define rb-lba 0)
(define rb-b 0)
(define rb-len 0)
(define(rb-flush)(begin(wr rb-lba buf)(set! rb-n 0)
(set! rb-b(+ rb-b 1))
(if(= rb-b spc)(begin(set! rb-cur(cdr rb-cur))(set! rb-b 0)
(if(null? rb-cur)t(set! rb-lba(clba(car rb-cur)))))
(set! rb-lba(+ rb-lba 1)))))
(define(rc1 l)(if(null? l)t(begin(bytes-set! buf rb-n(car l))
(set! rb-n(+ rb-n 1))(if(= rb-n 512)(rb-flush)t)
(rc1(cdr l)))))
(define(recv-begin n len)(begin(mnt)
(let((hit(dscan n)))(if(null? hit)()
(begin(if(=(car hit)1)(fch(car(cdr(cdr(cdr hit)))))t)
(let((cs(alc(ncl len)2 0)))(if(null? cs)()
(begin(ew(car(cdr hit))(car(cdr(cdr hit)))n(car cs)len)
(set! rb-cs cs)(set! rb-cur cs)(set! rb-lba(clba(car cs)))
(set! rb-b 0)(set! rb-n 0)(set! rb-len len)(car cs)))))))))
(define(recv-end)(begin(if(> rb-n 0)(rb-flush)t)(car rb-cs)))
