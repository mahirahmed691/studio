"""Story order: a personal edit told in the order things happened.

After the opener is chosen (it stays first: the hook beats chronology), the other shots keep their slots and
lengths, and the footage (with its speed) is re-dealt into them in the order it was filmed: the clip's capture
time, then the in-point within a clip, nudged so one clip doesn't play twice in a row when another can go between. Speed ramps stay where they are (a ramp is built for its slot). If any clip
would no longer cover its new slot, or the capture times are missing, nothing moves.
"""


def _need(sh):
    return sh.dur / sh.slow if sh.slow else sh.dur


def spread(order, before=None):
    """Time order, but never the same clip twice in a row when another clip can sit between them: the next
    different clip in time steps forward into the gap (the director would otherwise flag a repeated look)."""
    out = list(order)
    prev = before
    for k in range(len(out)):
        if prev is not None and out[k][0] is prev:
            j = next((j for j in range(k + 1, len(out)) if out[j][0] is not prev), None)
            if j is not None:
                out.insert(k, out.pop(j))
        prev = out[k][0]
    return out


def chrono(shots):
    """Reorder in place. Returns how many shots changed footage (0 = left as it was)."""
    slots = [i for i, sh in enumerate(shots) if i > 0 and sh.clip is not None and not sh.ramp]
    if len(slots) < 2 or any(not getattr(shots[i].clip, "taken", 0) for i in slots):
        return 0
    content = [(shots[i].clip, shots[i].src_in, shots[i].slow, shots[i].push) for i in slots]
    order = spread(sorted(content, key=lambda c: (c[0].taken, c[1])), shots[0].clip)
    if order == content:
        return 0
    plan = []
    for i, (clip, src_in, slow, push) in zip(slots, order):
        sh = shots[i]
        need = sh.dur / slow if slow else sh.dur
        if clip.kind == "video":
            if need > clip.duration - 0.05:
                return 0                                      # this clip can't fill that slot: keep the cut as is
            src_in = min(src_in, clip.duration - need - 0.05)
        plan.append((i, clip, max(0.0, src_in), slow, push))
    moved = 0
    for i, clip, src_in, slow, push in plan:
        sh = shots[i]
        if sh.clip is not clip or abs(sh.src_in - src_in) > 1e-3:
            moved += 1
        sh.clip, sh.src_in, sh.slow, sh.push = clip, src_in, slow, push
    return moved
