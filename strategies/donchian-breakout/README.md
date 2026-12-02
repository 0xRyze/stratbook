# donchian-breakout

A classic turtle-style breakout. Go long when the close breaks the highest high of the
previous 55 bars, short when it breaks the lowest low. Exit a long when price closes below
the 20-bar low (and the mirror for shorts). The initial stop is 2 x ATR(20). There is no
profit target, so a few large trends pay for many small false breakouts.
