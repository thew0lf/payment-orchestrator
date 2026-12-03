//! Issuing country and funding by BIN prefix, from a CSV file of `prefix,country,funding` rows.
//! The longest matching prefix wins. A card whose BIN is not in the table has neither fact.

use std::collections::HashMap;

#[derive(Clone, Debug, Default)]
pub struct BinTable {
    entries: HashMap<String, (String, String)>,
    longest: usize,
}

impl BinTable {
    /// Parses `prefix,country,funding` lines; blank lines and lines starting with `#` are skipped.
    pub fn parse(text: &str) -> Result<Self, String> {
        let mut t = BinTable::default();
        for (n, line) in text.lines().enumerate() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let cols: Vec<&str> = line.split(',').map(str::trim).collect();
            let [prefix, country, funding] = cols[..] else {
                return Err(format!("line {}: expected prefix,country,funding", n + 1));
            };
            if prefix.is_empty() || prefix.len() > 8 || !prefix.chars().all(|c| c.is_ascii_digit())
            {
                return Err(format!("line {}: prefix must be 1 to 8 digits", n + 1));
            }
            if country.len() != 2 || !country.chars().all(|c| c.is_ascii_uppercase()) {
                return Err(format!(
                    "line {}: country must be ISO 3166-1 alpha-2",
                    n + 1
                ));
            }
            if !matches!(funding, "credit" | "debit" | "prepaid" | "") {
                return Err(format!(
                    "line {}: funding is credit, debit or prepaid",
                    n + 1
                ));
            }
            t.longest = t.longest.max(prefix.len());
            t.entries.insert(
                prefix.to_string(),
                (country.to_string(), funding.to_string()),
            );
        }
        Ok(t)
    }

    /// Issuing country and funding for a BIN, or empty strings.
    pub fn lookup(&self, bin: &str) -> (String, String) {
        for len in (1..=self.longest.min(bin.len())).rev() {
            if let Some((c, f)) = self.entries.get(&bin[..len]) {
                return (c.clone(), f.clone());
            }
        }
        (String::new(), String::new())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn longest_prefix_wins_and_unknown_bins_are_empty() {
        let t = BinTable::parse("# test ranges\n4,US,credit\n411111,GB,debit\n").unwrap();
        assert_eq!(t.lookup("41111111"), ("GB".into(), "debit".into()));
        assert_eq!(t.lookup("42424242"), ("US".into(), "credit".into()));
        assert_eq!(t.lookup("55555555"), (String::new(), String::new()));
    }

    #[test]
    fn bad_rows_are_refused() {
        assert!(BinTable::parse("4111,usa,credit").is_err());
        assert!(BinTable::parse("41a1,US,credit").is_err());
        assert!(BinTable::parse("4111,US,charge").is_err());
        assert!(BinTable::parse("4111,US").is_err());
    }
}
