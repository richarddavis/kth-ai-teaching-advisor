import type { Register } from 'claude-code'

// The advisor needs no student personal data. When a prompt appears to contain a
// Swedish personal identity number (personnummer, checked with the Luhn digit),
// show a reminder. The prompt itself passes through unchanged and nothing is stored.

const PNR = /\b(?:19|20)?(\d{6})[-+]?(\d{4})\b/g

function luhn(ten: string): boolean {
  let sum = 0
  for (let i = 0; i < ten.length; i++) {
    let d = Number(ten[i]) * (i % 2 === 0 ? 2 : 1)
    if (d > 9) d -= 9
    sum += d
  }
  return sum % 10 === 0
}

function hasPersonnummer(text: string): boolean {
  for (const m of text.matchAll(PNR)) {
    const ten = (m[1] ?? "") + (m[2] ?? "")
    const month = Number(ten.slice(2, 4))
    const day = Number(ten.slice(4, 6))
    if (month >= 1 && month <= 12 && ((day >= 1 && day <= 31) || (day >= 61 && day <= 91)) && luhn(ten)) return true
  }
  return false
}

export const register: Register = on => {
  on('prompt.submit', ($, e, next) => {
    if (typeof e.text === 'string' && hasPersonnummer(e.text)) {
      $.ui.toast('KTH AI Teaching Advisor: this message seems to contain a personal identity number. Questions can be answered without student personal data; consider removing it.')
    }
    return next(e)
  })
}
