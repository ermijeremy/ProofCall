const test = require("node:test");
const assert = require("node:assert/strict");
const C = require("../../app/dashboard/static/recruitment-core.js");
const config = {
  purpose: "recruitment",
  training_date: "2099-12-15",
  training_location: "Actual venue",
  contact_source: "Permitted applicants",
  callback_number: "0901591903",
  session_one: "08:30 morning",
  session_two: "",
  clock_convention: "24h",
};
const lead = {
  lead_id: "one",
  name: "Demo recipient",
  phone_number: "+251900000001",
  contact_source: "Permitted applicants",
  contact_permission: true,
  do_not_contact: false,
};
const state = () => ({
  busy: false,
  connection: { status: "ready" },
  campaign: { config, assistant_id: "prepared" },
  dirty: false,
  lead,
  calls: [],
});
test("Ethiopian numbers normalize and malformed numbers are rejected", () => {
  assert.equal(C.phone("09 0000 0001"), "+251900000001");
  assert.equal(C.phone("0700000001"), "+251700000001");
  assert.equal(C.phone("+1 (202) 555-0100"), "+12025550100");
  assert.throws(() => C.phone("call-me"));
});
test("calling requires prepared settings, a named eligible contact and an idle phone", () => {
  assert.equal(C.block(state()), "");
  for (const change of [
    { busy: true },
    { connection: null },
    { dirty: true },
    { lead: null },
    { campaign: null },
    { campaign: { config, assistant_id: null } },
    { lead: { ...lead, name: "" } },
    { lead: { ...lead, do_not_contact: true } },
  ])
    assert.notEqual(C.block({ ...state(), ...change }), "");
});
test("outstanding calls prevent another call to the same contact", () => {
  assert.match(
    C.block({ ...state(), calls: [{ lead_id: "one", outstanding: true }] }),
    /outstanding/,
  );
  assert.equal(
    C.block({ ...state(), calls: [{ lead_id: "two", outstanding: true }] }),
    "",
  );
});
test("past dates and sample facts are explicitly identified", () => {
  assert.match(
    C.block({
      ...state(),
      campaign: {
        config: { ...config, training_date: "2000-01-01" },
        assistant_id: "ready",
      },
    }),
    /date/,
  );
  assert.match(
    C.block({
      ...state(),
      lead: { ...lead, contact_source: "sample; replace truthfully" },
    }),
    /sample/,
  );
  assert.equal(C.warnings(config).length, 0);
});
test("a questionnaire cannot silently become a recruitment call", () => {
  assert.match(
    C.block({
      ...state(),
      campaign: {
        config: { ...config, purpose: "questionnaire" },
        assistant_id: "ready",
      },
    }),
    /recruitment/,
  );
});
test("totals distinguish attempts and latest outcomes for unique contacts", () => {
  const calls = [
    { lead_id: "one", result_state: "needs_review" },
    {
      lead_id: "one",
      result_state: "ready",
      result: { outcome: "interested" },
    },
  ];
  const values = C.stats([lead], calls);
  assert.deepEqual(values, [
    ["Contacts", 1],
    ["Interested contacts", 0],
    ["Need review / follow-up", 1],
    ["Calls placed", 2],
  ]);
});

test('Ethiopian calendar input converts the same date and validates Pagume leap days', () => {
  assert.equal(C.ethiopianDateInput('2026-12-15'), '2019-04-06');
  assert.equal(C.ethiopianDateLabel('2026-12-15'), 'ታኅሣሥ 6፣ 2019 ዓ.ም.');
  assert.equal(C.gregorianFromEthiopian('2019-04-06'), '2026-12-15');
  assert.equal(C.gregorianFromEthiopian('2019-13-06'), '2027-09-11');
  assert.throws(() => C.gregorianFromEthiopian('2018-13-06'));
  assert.throws(() => C.gregorianFromEthiopian('2019-14-01'));
  assert.throws(() => C.gregorianFromEthiopian('2019-04-31'));
  for (const value of ['1900-03-01','2000-02-29','2027-09-11','2100-03-01']) {
    assert.equal(C.gregorianFromEthiopian(C.ethiopianDateInput(value)), value);
    const parts = new Intl.DateTimeFormat('en-u-ca-ethiopic', {year:'numeric',month:'numeric',day:'numeric',timeZone:'UTC'}).formatToParts(new Date(value+'T00:00:00Z'));
    const get = key => Number(parts.find(p => p.type===key).value);
    assert.equal(C.ethiopianDateInput(value), [get('year'),get('month'),get('day')].map((n,i)=>String(n).padStart(i?2:4,'0')).join('-'));
  }
});

test('Native Ethiopian dates display directly, include month 13, and compare against Ethiopian today', () => {
  assert.equal(C.ethiopianDateLabel('2019-04-06', 'ethiopian'), 'ታኅሣሥ 6፣ 2019 ዓ.ም.');
  assert.equal(C.ethiopianDateLabel('2019-13-06', 'ethiopian'), 'ጳጉሜን 6፣ 2019 ዓ.ም.');
  assert.throws(() => C.localDateParts('2018-13-06'));
  assert.equal(C.pastOrientation({training_date:'2000-01-01',training_calendar:'ethiopian'}), true);
  assert.equal(C.pastOrientation({training_date:'2091-13-06',training_calendar:'ethiopian'}), false);
});

test('An incomplete or invalid Ethiopian date gives a field warning without crashing controls', () => {
  for (const value of ['2018-13-06', '2019-04-', '2019-14-01']) {
    assert.ok(C.warnings({...config, training_date:value, training_calendar:'ethiopian'}).length > 0);
  }
});

test('specific caller readiness is independent of another available phone', () => {
  const connection = {status: 'ready', devices: [
    {id: 'a', status: 'busy'}, {id: 'b', status: 'idle'}]};
  assert.match(C.block({...state(), connection, gatewayId: 'a'}), /Selected caller/);
  assert.match(C.block({...state(), connection, gatewayId: 'removed'}), /Selected caller/);
  assert.equal(C.block({...state(), connection, gatewayId: 'b',
    calls: [{lead_id: 'another-recipient', outstanding: true}]}), '');
  assert.equal(C.block({...state(), connection, gatewayId: ''}), '');
});

test('history pagination bounds pages and never exposes the entire history', () => {
  const items=Array.from({length:37},(_,id)=>({id}));
  const first=C.paginate(items,0,10), next=C.paginate(items,1,10), last=C.paginate(items,999,10);
  assert.equal(first.items.length,10);assert.equal(first.first,1);assert.equal(first.last,10);
  assert.equal(first.pages,4);assert.equal(next.first,11);assert.equal(next.last,20);
  assert.equal(last.page,3);assert.equal(last.items.length,7);assert.equal(last.last,37);
  assert.equal(new Set([...first.items,...next.items].map(x=>x.id)).size,20);
});
test('history filtering, empty results and page-size changes clamp stale pages', () => {
  const empty=C.paginate([],3,10);assert.equal(empty.page,0);assert.equal(empty.pages,1);
  assert.equal(empty.first,0);assert.equal(empty.last,0);
  const filtered=C.paginate(['one','two'],4,10);assert.equal(filtered.page,0);assert.equal(filtered.total,2);
  assert.deepEqual(filtered.items,['one','two']);assert.equal(C.paginate([1],-1,0).page,0);
  assert.equal(C.paginate(Array(37),3,20).page,1);
});
