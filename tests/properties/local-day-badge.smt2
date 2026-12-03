; Run with z3 tests/properties/local-day-badge.smt2 (expected: unsat, sat).
; Model one successful, serial badge update at integer millisecond precision.
; Local YYYY-MM-DD keys are represented by civil day ordinals; ICU/timezone
; lookup and string formatting are exercised separately in rate-limit.test.js.
(set-logic QF_LIA)
(declare-const previousMs Int)
(declare-const currentMs Int)
(declare-const previousOffsetMinutes Int)
(declare-const currentOffsetMinutes Int)
(declare-const previousCivilDay Int)
(declare-const currentCivilDay Int)
(declare-const previousCount Int)
(define-fun localMs ((utc Int) (offsetMinutes Int)) Int (+ utc (* 60000 offsetMinutes)))
(define-fun inCivilDay ((wallMs Int) (day Int)) Bool
  (and (<= (* day 86400000) wallMs) (< wallMs (* (+ day 1) 86400000))))
(define-fun storedKey ((wallMs Int)) Int (div wallMs 86400000))
(define-fun consumed ((oldKey Int) (newKey Int) (count Int)) Int
  (ite (= oldKey newKey) (+ count 1) 1))

(assert (<= previousMs currentMs))
(assert (and (<= 0 previousCount) (< previousCount 9007199254740991)))
(assert (inCivilDay (localMs previousMs previousOffsetMinutes) previousCivilDay))
(assert (inCivilDay (localMs currentMs currentOffsetMinutes) currentCivilDay))
(define-fun expected () Int
  (ite (= previousCivilDay currentCivilDay) (+ previousCount 1) 1))

; All successive readings and offsets, including an intervening offset change.
(push)
(assert (distinct expected
  (consumed (storedKey (localMs previousMs previousOffsetMinutes))
            (storedKey (localMs currentMs currentOffsetMinutes)) previousCount)))
(check-sat)
(pop)

; Pre-a5433834: two visits straddling local midnight in Kolkata retain the old count.
(assert (= previousOffsetMinutes 330))
(assert (= currentOffsetMinutes 330))
(assert (= currentCivilDay 0))
(assert (= previousCivilDay (- 1)))
(assert (= currentMs (+ previousMs 1)))
(assert (= previousCount 3))
(define-fun legacyCount () Int (consumed (storedKey previousMs) (storedKey currentMs) previousCount))
(assert (distinct legacyCount expected))
(check-sat)
(get-value (previousMs currentMs previousCivilDay currentCivilDay expected legacyCount))
