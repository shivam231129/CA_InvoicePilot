export const ITC = {
  claim: "Claim", blocked: "Blocked, section 17(5)", hold: "Hold for now", none: "No credit",
  reverse: "Reverse / Reduce ITC",
};
/** A credit note takes credit back, so it can never be claimed, and only a credit note can be reversed. */
export const itcChoices = (documentType) =>
  Object.entries(ITC).filter(([v]) => v !== (documentType === "credit_note" ? "claim" : "reverse"));
export const TDS_EXCLUDED = "Hold / Excluded";
export const NATURES = {
  none: "TDS does not apply", goods: "Purchase of goods", contractor: "Contract work, transport, labour",
  professional: "Professional fees", technical: "Technical services", director: "Director's fees",
  commission: "Commission or brokerage", rent_property: "Rent of land, building or furniture",
  rent_machinery: "Rent of plant or machinery",
};
export const MATCH = {
  matched: ["Matched", "bg-emerald-100 text-emerald-800"],
  mismatch: ["Different", "bg-red-100 text-red-800"],
  probable: ["Same amount, other number", "bg-amber-100 text-amber-900"],
  not_in_books: ["No bill here", "bg-orange-100 text-orange-900"],
  not_in_2b: ["Supplier has not reported", "bg-red-100 text-red-800"],
  not_checked: ["GSTR-2B not uploaded yet", "bg-slate-100 text-slate-700"],
  not_expected: ["Not expected in GSTR-2B", "bg-slate-100 text-slate-700"],
};
export const monthName = (iso) =>
  new Date(`${iso.slice(0, 7)}-01T00:00:00`).toLocaleDateString("en-IN", { month: "long", year: "numeric" });
