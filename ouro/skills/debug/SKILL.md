---
description: How to find the cause of a hard bug. Use it when the cause isn't clear from the error, the wrong value comes from somewhere else, it only happens sometimes, or a first fix didn't work.
when: root cause, flaky, intermittent*, not always, randomly fail*, fail* randomly, crash* randomly, only sometimes, sometimes fail*, sometimes crash*, still broken, still fail*, still crash*, still wrong
---
Don't change the code until you can say what is wrong and why. A fix without that hides the bug.

1. **Reproduce it** with one small command. Write down what you expected and what happened. If you can't reproduce it, find out what is different: input, order, state left by an earlier call, time, folder, versions.
2. **Read the whole error**, from the bottom up to the first line in this project. The place that crashes is often not the place that is wrong: ask where the bad value came from.
3. **Follow the value back.** Print it at each step, in a small script that calls the real functions, until you find the first place where it is wrong. Halve the distance each time instead of reading everything.
4. **Name one possible cause and test it** with something that would prove you wrong. If it was wrong, say so and take the next one. Change one thing at a time.
5. Look closely at the usual hiding places:
   - a list or dictionary that is shared or changed in place, default arguments such as `items=[]`, a cache that isn't cleared or whose key leaves something out
   - off by one, `<` instead of `<=`, integer division, rounding, time zones
   - an `except` that swallows the real error, a default value that hides a missing one
   - text and number mixed up, upper and lower case, spaces, encoding
   - the same mistake in similar code nearby: search for it
6. **Fix it where it starts**, not where it shows. A `try`, an `if x is None` or a copy at the place of the crash is usually the wrong fix.
7. Prove the fix with a test, run the related tests, and remove every print and script you added for the search.

After two fixes that didn't work, stop changing things and start again at step 1: something you believe is wrong.

In your answer, say what the cause was, how you know, and where else it had an effect.
