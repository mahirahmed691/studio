"""Speed ramps: normal → eased into K× slow → eased back to normal, inside one shot.

Speed is 1 before `a`, eases to 1/K over `r` seconds (source time), holds, eases back by `a+w`.
Output time f(x) is the integral of the stretch factor, so f is smooth and f'(x) is 1 → K → 1.
All times are source seconds measured from the shot's in-point.
"""
RAMP_WORDS = ("pour", "drip", "drizzl", "ribbon", "fold", "dipper", "flow", "stir", "splash", "lift", "cut", "spoon")


def out_len(L_in, K, w, r):
    """Output seconds produced by L_in source seconds containing one ramp."""
    return L_in + (K - 1) * (w - r)


def solve(out_dur, K, hold, r=0.15, margin=0.3):
    """Pick (K, w, L_in) so one ramp fits a shot of out_dur seconds. Returns None if it can't."""
    w = hold + 2 * r
    for k in (K, K * 0.75, K * 0.5):
        if k < 1.5:
            break
        L_in = out_dur - (k - 1) * (w - r)
        if L_in >= w + margin:
            return {"K": round(k, 3), "w": round(w, 3), "r": r, "L_in": round(L_in, 3)}
    return None


def place(params, peak_rel):
    """Centre the slow part on the moment of peak action (source seconds from the in-point)."""
    a = peak_rel - params["w"] / 2
    a = max(0.12, min(a, params["L_in"] - params["w"] - 0.12))
    return dict(params, a=round(a, 3))


def setpts_expr(p):
    """ffmpeg setpts expression (source time x = T-STARTT) for ramp p = {K, a, w, r}."""
    K, a, w, r = p["K"], p["a"], p["w"], p["r"]
    b = a + w
    P1 = a + r + (K - 1) * r / 2
    P2 = P1 + K * (w - 2 * r)
    P3 = P2 + K * r - (K - 1) * r / 2
    x = "(T-STARTT)"
    f = (f"if(lt({x},{a}),{x},"
         f"if(lt({x},{a + r}),{a}+({x}-{a})+{K - 1}*pow({x}-{a},2)/{2 * r},"
         f"if(lt({x},{b - r}),{P1}+{K}*({x}-{a + r}),"
         f"if(lt({x},{b}),{P2}+{K}*({x}-{b - r})-{K - 1}*pow({x}-{b - r},2)/{2 * r},"
         f"{P3}+({x}-{b})))))")
    return f"setpts='({f})/TB'"


def f_out(p, x):
    """Python mirror of setpts_expr, used by tests and to time SFX."""
    K, a, w, r = p["K"], p["a"], p["w"], p["r"]
    b = a + w
    P1 = a + r + (K - 1) * r / 2
    P2 = P1 + K * (w - 2 * r)
    P3 = P2 + K * r - (K - 1) * r / 2
    if x < a:
        return x
    if x < a + r:
        return a + (x - a) + (K - 1) * (x - a) ** 2 / (2 * r)
    if x < b - r:
        return P1 + K * (x - (a + r))
    if x < b:
        return P2 + K * (x - (b - r)) - (K - 1) * (x - (b - r)) ** 2 / (2 * r)
    return P3 + (x - b)


def wants_ramp(clip):
    text = (clip.description + " " + clip.name).lower()
    return clip.hero or any(wd in text for wd in RAMP_WORDS)
