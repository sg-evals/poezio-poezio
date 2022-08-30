// Copyright (C) 2018-2099 The crate authors.
//
// This program is free software: you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation, either version 3 of the License, or (at your
// option) any later version.
//
// This program is distributed in the hope that it will be useful, but WITHOUT
// ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
// FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License
// for more details.
//
// You should have received a copy of the GNU General Public License
// along with this program. If not, see <https://www.gnu.org/licenses/>.

use crate::error::Error;

use std::collections::HashMap;
use std::fmt;
use std::fs;
use std::io::{BufRead, BufReader, BufWriter, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::str::FromStr;
use std::sync::LazyLock;

use configparser::ini::Ini;
use jid::Jid;
use nom::{
    bytes::complete::{is_not, tag, take_until1},
    character::complete::space0,
    sequence::tuple,
    IResult,
};

#[derive(Clone, Debug, Hash, Eq, PartialEq)]
pub(crate) enum ConfigValue {
    Bool(bool),
    UInt(u64),
    Int(i64),
    String(String),
}

impl ConfigValue {
    pub(crate) fn to_bool<S: Into<String>>(val: S) -> Result<ConfigValue, Error> {
        let val: String = val.into();
        Ok(match val.trim().to_lowercase().as_str() {
            "t" | "true" | "y" | "yes" | "on" | "1" => ConfigValue::Bool(true),
            "f" | "false" | "n" | "no" | "off" | "0" => ConfigValue::Bool(false),
            _ => return Err(Error::InvalidValueType(val)),
        })
    }

    pub(crate) fn to_uint<S: Into<String>>(val: S) -> Result<ConfigValue, Error> {
        let val: String = val.into();
        u64::from_str(val.as_str())
            .map(|v| ConfigValue::UInt(v))
            .map_err(|_| Error::InvalidValueType(val))
    }

    pub(crate) fn to_int<S: Into<String>>(val: S) -> Result<ConfigValue, Error> {
        let val: String = val.into();
        i64::from_str(val.as_str())
            .map(|v| ConfigValue::Int(v))
            .map_err(|_| Error::InvalidValueType(val))
    }

    pub(crate) fn to_string<S: Into<String>>(val: S) -> Result<ConfigValue, Error> {
        Ok(ConfigValue::String(val.into()))
    }
}

impl fmt::Display for ConfigValue {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{}",
            match self {
                ConfigValue::Bool(b) => b.to_string(),
                ConfigValue::UInt(i) => i.to_string(),
                ConfigValue::Int(i) => i.to_string(),
                ConfigValue::String(s) => s.to_string(),
            }
        )
    }
}

#[derive(Debug)]
struct ConfigParsed {
    section_found: bool,
    key_found: bool,
    offset: u64,
}

fn parse_section(i: &str) -> IResult<&str, &str> {
    let (i, (_, _, _, section, _)) =
        tuple((space0, tag("["), space0, take_until1("]"), space0))(i)?;
    Ok((i, section))
}

fn parse_assignment(i: &str) -> IResult<&str, &str> {
    let (i, (_, key)) = tuple((space0, is_not("= \t\r\n")))(i)?;
    Ok((i, key))
}

pub(crate) static DEFAULT_CONFIG: LazyLock<HashMap<&str, HashMap<&str, ConfigValue>>> =
    LazyLock::new(|| HashMap::new());

pub(crate) struct ConfigBuilder<'a> {
    filename: PathBuf,
    default_section: Option<&'a str>,
    defaults: Option<&'a HashMap<&'a str, HashMap<&'a str, ConfigValue>>>,
}

impl<'a> ConfigBuilder<'a> {
    pub(crate) fn with_default_section(mut self, name: &'a str) -> ConfigBuilder<'a> {
        self.default_section = Some(name);
        self
    }

    pub(crate) fn with_defaults(
        mut self,
        defaults: &'a HashMap<&'a str, HashMap<&'a str, ConfigValue>>,
    ) -> ConfigBuilder<'a> {
        self.defaults = Some(defaults);
        self
    }

    /// Builds the Config object
    pub(crate) fn build(self) -> Result<Config<'a>, Error> {
        let filename: PathBuf = self.filename;
        let mut ini = Ini::new();
        ini.load::<&Path>(filename.as_ref())
            .map_err(|_| Error::UnableToOpenConfigFile(filename.clone()))?;

        Ok(Config {
            filename,
            defaults: self.defaults.unwrap_or(&DEFAULT_CONFIG),
            default_section: self.default_section.unwrap_or("Poezio"),
            ini: Ini::new(),
        })
    }
}

#[derive(Debug)]
pub(crate) struct Config<'a> {
    filename: PathBuf,
    defaults: &'a HashMap<&'a str, HashMap<&'a str, ConfigValue>>,
    default_section: &'a str,
    ini: Ini,
}

impl<'a> Config<'a> {
    pub(crate) fn builder<P: Into<PathBuf>>(filename: P) -> ConfigBuilder<'a> {
        ConfigBuilder {
            filename: filename.into(),
            default_section: None,
            defaults: None,
        }
    }

    fn parse<R: Read + BufRead>(
        mut reader: R,
        key: String,
        section: String,
    ) -> Result<ConfigParsed, Error> {
        let mut line = String::new();
        let mut clear_offset: usize = 0;
        let mut sections_found: Vec<usize> = Vec::new();
        let mut current_section: Option<String> = None;
        let mut key_found = false;

        loop {
            let len = reader.read_line(&mut line)?;

            // EOF
            if len == 0 {
                if current_section == Some(section) {
                    sections_found.push(clear_offset);
                }
                break;
            }

            if let Ok((_, new_section)) = parse_section(&line.as_ref()) {
                // Save offset of the section we're looking for, before replacing `current_section`
                // value.
                if current_section == Some(section.clone()) {
                    sections_found.push(clear_offset);
                }

                current_section = Some(String::from(new_section));
            } else if let Ok((_, new_key)) = parse_assignment(line.as_ref()) {
                if current_section == Some(section.clone()) && key == new_key {
                    sections_found.push(clear_offset);
                    key_found = true;
                    break;
                }
            }

            clear_offset = clear_offset + len;
            line = String::new();
        }

        let offset = {
            if sections_found.len() > 0 {
                sections_found[sections_found.len() - 1]
            } else {
                // If the section doesn't exist, we want to use the latest offset we've seen
                clear_offset
            }
        };

        Ok(ConfigParsed {
            section_found: sections_found.len() > 0,
            key_found,
            offset: u64::try_from(offset)?,
        })
    }

    fn write<R: Read + BufRead, W: Write>(
        reader: &mut R,
        writer: &mut W,
        parsed: ConfigParsed,
        key: String,
        value: String,
        section: String,
    ) -> Result<(), Error> {
        let value = value.trim();

        // Write up to offset value
        let mut buffer: Vec<u8> = Vec::new();
        buffer.resize(usize::try_from(parsed.offset)?, 0u8);
        reader.read(&mut buffer)?;
        writer.write(&buffer)?;

        // Write new section
        if !parsed.section_found {
            writer.write(&format!("[{}]\n", section).as_bytes())?;
        }

        // Write new key.
        writer.write(&format!("{} = {}\n", key, value).as_bytes())?;

        // If key was found in original config, skip it
        if parsed.key_found {
            {
                let mut buffer = String::new();
                let _ = reader.read_line(&mut buffer)?;
            }
        }

        let mut buffer = String::new();
        reader.read_to_string(&mut buffer)?;
        writer.write(buffer.as_bytes())?;

        Ok(())
    }

    /// Write config file with the least modification to the original file, and replace the
    /// original.
    pub(crate) fn write_to_file(
        &self,
        key: &str,
        value: ConfigValue,
        section: &str,
    ) -> Result<(), Error> {
        let key = key.trim().to_lowercase();
        let value = format!("{}", value);
        let section = section.trim().to_lowercase();
        let tempfile = self.filename.with_extension("tmp");

        // Copy the file
        {
            let in_file = fs::File::open::<&Path>(self.filename.as_ref())?;
            let mut reader = BufReader::new(in_file);
            let mut out_file = fs::File::create(&tempfile)?;
            let mut writer = BufWriter::new(&mut out_file);

            let parsed = Config::parse(&mut reader, section.clone(), key.clone())?;
            reader.seek(SeekFrom::Start(0))?;
            Config::write(&mut reader, &mut writer, parsed, key, value, section)?;
        }

        fs::rename(tempfile, self.filename.clone())?;

        Ok(())
    }

    /// Sets a key/value pair in memory and updates the config file.
    pub(crate) fn set(
        &mut self,
        key: &str,
        value: ConfigValue,
        section: Option<Jid>,
    ) -> Result<(), Error> {
        let section: String = section
            .map(|jid| jid.to_string())
            .unwrap_or(String::from("default"));
        self.write_to_file(key.clone(), value.clone(), section.as_str())?;
        let _ = self.ini.set(section.as_str(), key, Some(value.to_string()));
        Ok(())
    }

    /// Fetches a value
    pub(crate) fn get(
        &self,
        key: &str,
        section: Option<Jid>,
    ) -> Result<Option<ConfigValue>, Error> {
        let section: String = section
            .map(|jid| jid.to_string())
            .unwrap_or(String::from("default"));
        let value = self.ini.get(&section, key);
        let default = self
            .defaults
            .get(section.as_str())
            .map(|section| section.get(key));

        Ok(match (default, value) {
            // Default exists, value exists
            (Some(Some(def)), Some(val)) => Some(match def {
                ConfigValue::Bool(_) => ConfigValue::to_bool(val.clone())?,
                ConfigValue::UInt(_) => ConfigValue::to_uint(val.clone())?,
                ConfigValue::Int(_) => ConfigValue::to_int(val.clone())?,
                ConfigValue::String(_) => ConfigValue::to_string(val.clone())?,
            }),
            // Default exists, value doesn't
            (Some(Some(def)), _) => Some(def.clone()),
            // Default doesn't exist, value does
            // XXX: How do we know what type to return?
            (_, Some(val)) => Some(ConfigValue::to_string(val)?),
            _ => None,
        })
    }

    pub(crate) fn getbool(&self, key: &str, section: Option<Jid>) -> Result<Option<bool>, Error> {
        match self.get(key, section)? {
            Some(ConfigValue::Bool(v)) => Ok(Some(v)),
            Some(v) => Err(Error::InvalidConfigValueType(v)),
            None => Ok(None),
        }
    }

    pub(crate) fn getuint(&self, key: &str, section: Option<Jid>) -> Result<Option<u64>, Error> {
        match self.get(key, section)? {
            Some(ConfigValue::UInt(v)) => Ok(Some(v)),
            Some(v) => Err(Error::InvalidConfigValueType(v)),
            None => Ok(None),
        }
    }

    pub(crate) fn getint(&self, key: &str, section: Option<Jid>) -> Result<Option<i64>, Error> {
        match self.get(key, section)? {
            Some(ConfigValue::Int(v)) => Ok(Some(v)),
            Some(v) => Err(Error::InvalidConfigValueType(v)),
            None => Ok(None),
        }
    }

    pub(crate) fn getstring(
        &self,
        key: &str,
        section: Option<Jid>,
    ) -> Result<Option<String>, Error> {
        match self.get(key, section)? {
            Some(ConfigValue::String(v)) => Ok(Some(v)),
            Some(v) => Err(Error::InvalidConfigValueType(v)),
            None => Ok(None),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::BufReader;

    #[test]
    fn parse_section_and_key_exist() {
        let file = String::from("[section1]\n  key1= value1\n");
        let mut reader = BufReader::new(file.as_bytes());
        let parsed =
            Config::parse(&mut reader, String::from("key1"), String::from("section1")).unwrap();

        assert_eq!(parsed.section_found, true);
        assert_eq!(parsed.key_found, true);
        assert_eq!(parsed.offset, u64::try_from("[section1]\n".len()).unwrap());
    }

    #[test]
    fn parse_section_exists_key_doesnt() {
        let file = String::from("[section1]\nkey1 = value1\nkey2 = value2\n");
        let mut reader = BufReader::new(file.as_bytes());
        let parsed =
            Config::parse(&mut reader, String::from("key3"), String::from("section1")).unwrap();

        assert_eq!(parsed.section_found, true);
        assert_eq!(parsed.key_found, false);
        assert_eq!(parsed.offset, u64::try_from(file.len()).unwrap());
    }

    #[test]
    fn parse_section_doesnt_exists_key_does() {
        let file = String::from("[section2]\nkey1 = value1\nkey2 = value2\n");
        let mut reader = BufReader::new(file.as_bytes());
        let parsed =
            Config::parse(&mut reader, String::from("key1"), String::from("section1")).unwrap();

        assert_eq!(parsed.section_found, false);
        assert_eq!(parsed.key_found, false);
        assert_eq!(parsed.offset, u64::try_from(file.len()).unwrap());
    }

    #[test]
    fn parse_duplicate_section_key_exists() {
        let file = String::from(
            r#"
            [section1]
            key1 = value1
            [section2]
            key2 = value2
            [section1]
            key3 = value3
        "#,
        );
        let offset = u64::try_from(
            r#"
            [section1]
            key1 = value1
            [section2]
            key2 = value2
            [section1]
"#
            .len(),
        )
        .unwrap();
        let mut reader = BufReader::new(file.as_bytes());
        let parsed =
            Config::parse(&mut reader, String::from("key3"), String::from("section1")).unwrap();

        assert_eq!(parsed.section_found, true);
        assert_eq!(parsed.key_found, true);
        assert_eq!(parsed.offset, offset);
    }

    #[test]
    fn parse_duplicate_section_key_exists2() {
        let file = String::from(
            r#"
            [section1]
            key1 = value1
            [section1]
            key2 = value2
        "#,
        );
        let offset = u64::try_from(
            r#"
            [section1]
            key1 = value1
            [section1]
"#
            .len(),
        )
        .unwrap();
        let mut reader = BufReader::new(file.as_bytes());
        let parsed =
            Config::parse(&mut reader, String::from("key2"), String::from("section1")).unwrap();

        assert_eq!(parsed.section_found, true);
        assert_eq!(parsed.key_found, true);
        assert_eq!(parsed.offset, offset);
    }

    #[test]
    fn parse_offset() {
        let file = String::from(
            r#"
            [section1]
            key1 = value1
            [section2]
            key2 = value2
            [section3]
            key2 = value2
        "#,
        );
        let offset = u64::try_from(
            r#"
            [section1]
            key1 = value1
"#
            .len(),
        )
        .unwrap();
        let mut reader = BufReader::new(file.as_bytes());
        let parsed =
            Config::parse(&mut reader, String::from("key3"), String::from("section1")).unwrap();

        assert_eq!(parsed.section_found, true);
        assert_eq!(parsed.key_found, false);
        assert_eq!(parsed.offset, offset);
    }

    #[test]
    fn write_assignment() {
        let before = String::from("[section1]\n");
        let after = String::from("[section1]\nkey1 = value1\n");
        let parsed = ConfigParsed {
            section_found: true,
            key_found: false,
            offset: u64::try_from("[section1]\n".len()).unwrap(),
        };

        let mut reader = before.as_bytes();
        let mut writer: Vec<u8> = vec![];
        Config::write(
            &mut reader,
            &mut writer,
            parsed,
            String::from("key1"),
            String::from("value1"),
            String::from("section1"),
        )
        .unwrap();
        assert_eq!(writer, after.as_bytes());
    }

    #[test]
    fn write_assignment_remainder() {
        let before = String::from("[section1]\n[section2]\n");
        let after = String::from("[section1]\nkey1 = value1\n[section2]\n");
        let parsed = ConfigParsed {
            section_found: true,
            key_found: false,
            offset: u64::try_from("[section1]\n".len()).unwrap(),
        };

        let mut reader = before.as_bytes();
        let mut writer: Vec<u8> = vec![];
        Config::write(
            &mut reader,
            &mut writer,
            parsed,
            String::from("key1"),
            String::from("value1"),
            String::from("section1"),
        )
        .unwrap();
        assert_eq!(writer, after.as_bytes());
    }

    #[test]
    fn write_assignment_key_exists() {
        let before = String::from("[section1]\nkey1 = value2\n[section3]\nkey3 = value2\n");
        let after = String::from("[section1]\nkey1 = value1\n[section3]\nkey3 = value2\n");
        let parsed = ConfigParsed {
            section_found: true,
            key_found: true,
            offset: u64::try_from("[section1]\n".len()).unwrap(),
        };

        let mut reader = before.as_bytes();
        let mut writer: Vec<u8> = vec![];
        Config::write(
            &mut reader,
            &mut writer,
            parsed,
            String::from("key1"),
            String::from("value1"),
            String::from("section1"),
        )
        .unwrap();
        assert_eq!(writer, after.as_bytes());
    }

    #[test]
    fn write_assignment_no_section() {
        let before = String::from("[section3]\nkey3 = value2\n");
        let after = String::from("[section3]\nkey3 = value2\n[section1]\nkey1 = value1\n");
        let parsed = ConfigParsed {
            section_found: false,
            key_found: false,
            offset: u64::try_from("[section3]\nkey3 = value2\n".len()).unwrap(),
        };

        let mut reader = before.as_bytes();
        let mut writer: Vec<u8> = vec![];
        Config::write(
            &mut reader,
            &mut writer,
            parsed,
            String::from("key1"),
            String::from("value1"),
            String::from("section1"),
        )
        .unwrap();
        assert_eq!(writer, after.as_bytes());
    }
}
