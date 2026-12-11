"""Deterministic, bounded research subscriptions alongside user-owned watchlists."""
from datetime import date


def selected_levels(candidate):
    """Freeze up to three references on EACH side, retaining the global leader.

    Nearby choices use the report's prior close, never a subsequent reaction.
    All other positive levels remain in the immutable discovery report.
    """
    selected=[]
    price=candidate.get("previous_close")
    for side in ("CE","PE"):
        refs=[r for r in candidate.get("levels",[]) if r.get("side")==side and r.get("reference_reasons")]
        refs.sort(key=lambda r:(r.get("rank",10**9),float(r["strike"]),r["identity"]))
        chosen=refs[:1]
        if price:
            for above in (True,False):
                nearby=[r for r in refs if any(s.startswith("nearby_") for s in r["reference_reasons"])
                        and (float(r["strike"])>=price)==above]
                nearby.sort(key=lambda r:(abs(float(r["strike"])-price),r["identity"]))
                if nearby and nearby[0] not in chosen:
                    chosen.append(nearby[0])
        for item in refs:
            if len(chosen)>=3: break
            if item not in chosen: chosen.append(item)
        selected.extend(chosen)
    return selected


def allocate(report, universe, required_tokens, quotes, session, *, priority_symbols=(), limit=3000,
             installed_references=None):
    """Reserve existing pins/detail subscriptions first; expose every budget miss.

    Provisional candidates may collect evidence; allocation is not a claim of
    verified universe eligibility. No full-expiry totals are inferred here.
    """
    tokens=set(required_tokens)
    status=dict(cash_symbols=[],option_symbols=[],capacity_waiting=[],unmapped=[],
                token_count=len(tokens),limit=limit,quotes={},reference_scope="Frozen references, not the full option expiry")
    if not report or report.get("target_session")!=session or not universe:
        return tokens,status
    candidates=[r for r in report.get("results",[]) if r.get("status")!="excluded"]
    references = None
    if installed_references is not None:
        # A newer pre-open report may change its selected strikes or exclude a
        # stock. The encounter recorder retains its already-frozen parents, so
        # subscription selection must follow those parents, not the new ranks.
        references = {}
        for parent in installed_references:
            if parent["session"] == session:
                references.setdefault(parent["symbol"], []).append(
                    dict(identity=parent["identity"], strike=parent["level"]))
        source = {r["symbol"]: r for r in report.get("results", [])}
        candidates = [dict(symbol=symbol, previous_close=source.get(symbol, {}).get("previous_close"))
                      for symbol in references]
    def refs_for(row):
        return references[row["symbol"]] if references is not None else selected_levels(row)
    contracts={c.identity:c for c in universe.contracts if c.expiry>=date.fromisoformat(session)}
    priority={s:i for i,s in enumerate(priority_symbols)}
    def distance(row):
        q=quotes.get(universe.equities.get(row["symbol"])) or {}
        price=q.get("price") if q.get("quality")=="fresh" else row.get("previous_close")
        return min((abs(price/float(r["strike"])-1) for r in refs_for(row)),default=float("inf")) if price else float("inf")
    candidates.sort(key=lambda r:(priority.get(r["symbol"],len(priority)),distance(r),r["symbol"]))
    # Broad cash discovery does not displace existing user subscriptions.
    for row in candidates:
        symbol=row["symbol"]
        token=universe.equities.get(symbol)
        if token is None:
            status["unmapped"].append(symbol)
        elif len(tokens|{token})<=limit:
            tokens.add(token)
            status["cash_symbols"].append(symbol)
            if token in quotes: status["quotes"][symbol]=quotes[token]
        else:
            status["capacity_waiting"].append(symbol)
    for row in candidates:
        symbol=row["symbol"]
        if symbol not in status["cash_symbols"]: continue
        refs=refs_for(row)
        mapped=[contracts.get(r["identity"]) for r in refs]
        if not refs or not all(mapped):
            if refs and symbol not in status["unmapped"]: status["unmapped"].append(symbol)
            continue
        wanted={c.token for c in mapped}
        if len(tokens|wanted)>limit:
            status["capacity_waiting"].append(symbol)
            continue
        tokens.update(wanted)
        status["option_symbols"].append(symbol)
    status["token_count"]=len(tokens)
    status["capacity_waiting"]=sorted(set(status["capacity_waiting"]))
    return tokens,status
