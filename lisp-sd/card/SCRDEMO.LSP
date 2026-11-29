; SCRDEMO.LSP - sample screen app for SCR.LSP: a launcher
; list with a moving selection row.  Load SCR.LSP first,
; pick a backend with scr-backend, then call demo1 to
; draw the first screen and demo2 to move the selection
; down one row and redraw.  Text is lists of char codes;
; the spelling of each list is in its trailing comment
; where it fits: title is TANGLISP LAUNCHER, then the
; rows WORLDS, FILES, I2C SCAN, SETTINGS, status READY.
(define d-title (quote (84 65 78 71 76 73 83 80 32 76 65 85 78 67 72 69 82)))
(define d-w (quote (87 79 82 76 68 83)))
(define d-f (quote (70 73 76 69 83)))
(define d-i (quote (73 50 67 32 83 67 65 78)))
(define d-s (quote (83 69 84 84 73 78 71 83)))
(define d-r (quote (82 69 65 68 89)))
(define(demo1)(begin(scr-clear)(scr-put 2 1 d-title)
(scr-puta 4 3 d-w 1)(scr-put 4 4 d-f)(scr-put 4 5 d-i)
(scr-put 4 6 d-s)(scr-put 0 14 d-r)(scr-flush)))
(define(demo2)(begin(scr-put 4 3 d-w)(scr-puta 4 4 d-f 1)(scr-flush)))
