-- Second line of defence (PP-04): services never log card data, and this filter drops anything
-- card-like before a record leaves the node. A digit run of 13 to 19 digits (spaces or dashes
-- allowed) that passes the Luhn check becomes "[redacted]", as does any value under a card or bank
-- field name. Returns code 2 (record changed) only when something was redacted.

local MASK = "[redacted]"
local SENSITIVE = {
  pan = true, card_number = true, cardnumber = true, cvv = true, cvc = true, cvv2 = true,
  account_number = true, accountnumber = true, routing_number = true, routingnumber = true, iban = true,
}

local function luhn(digits)
  local sum, alt = 0, false
  for i = #digits, 1, -1 do
    local d = tonumber(digits:sub(i, i))
    if alt then
      d = d * 2
      if d > 9 then d = d - 9 end
    end
    sum = sum + d
    alt = not alt
  end
  return sum % 10 == 0
end

local function scrub_string(s)
  local changed = false
  local out = s:gsub("%d[%d %-]*%d", function(run)
    local digits = run:gsub("[ %-]", "")
    if #digits >= 13 and #digits <= 19 and luhn(digits) then
      changed = true
      return MASK
    end
    return run
  end)
  return out, changed
end

local function scrub(v)
  if type(v) == "string" then
    return scrub_string(v)
  elseif type(v) == "table" then
    local changed = false
    for k, x in pairs(v) do
      if type(k) == "string" and SENSITIVE[k:lower():gsub("%-", "_")] then
        if x ~= MASK then
          v[k] = MASK
          changed = true
        end
      else
        local nx, c = scrub(x)
        if c then
          v[k] = nx
          changed = true
        end
      end
    end
    return v, changed
  end
  return v, false
end

function cb_redact(tag, timestamp, record)
  local out, changed = scrub(record)
  if changed then
    return 2, timestamp, out
  end
  return 0, timestamp, record
end
