/* Optional additive context; older running backends can omit these fields. */
window.SessionContext = (() => {
  const labels = {continuous:"Continuous trading", preopen_indicative:"Indicative pre-open",
    closing_process:"Closing auction / transition", outside_continuous_session:"Outside continuous trading",
    calendar_unverified:"Calendar unverified", special_hours_unverified:"Special hours unverified",
    closed_day:"Non-trading day", cash_cas_eligibility_unknown:"Cash session eligibility unknown"};
  function phase(value) { return labels[value] || "Unavailable"; }
  function opening(value, h) {
    if (!value) return "";
    const {line,fmt,pct,timeLabel} = h;
    let result=line("Opening observation",value.opening_minute_observed
      ? "Sample recorded during 09:15; not the first exchange tick"
      : value.first_observed_source_at ? "Late start · opening path unobserved" : "Indicative pre-open only");
    if (value.first_observed_source_at) {
      result+=line("First observed cash · ₹",fmt(value.first_observed_price));
      result+=line("First source / receipt · IST",`${timeLabel(value.first_observed_source_at)} / ${timeLabel(value.first_observed_received_at)}`);
      result+=line("Reported open · ₹",fmt(value.provider_session_open));
      result+=line("Reported opening gap",pct(value.opening_gap_pct));
      result+=line("Opening evidence", "Reported open is separate from recorded price history");
    }
    if (value.preopen_last) result+=line("Pre-open", "Indicative observations retained; not a confirmed opening path");
    return result;
  }
  function health(value, h) {
    if (!value) return "";
    return h.line("Cash phase",phase(value.cash?.phase))
      +h.line("Cash continuous end · IST",h.timeLabel(value.cash?.continuous_end))
      +h.line("Stock F&O phase",phase(value.derivatives?.phase))
      +h.line("Stock F&O continuous end · IST",h.timeLabel(value.derivatives?.continuous_end))
      +h.line("Recorded research", "Existing v1 alerts and outcomes retain their original session clock");
  }
  return {phase,opening,health};
})();
