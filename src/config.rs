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

use std::cell::LazyCell;
use std::collections::HashMap;
use std::fmt;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::PathBuf;
use std::str::FromStr;

use configparser::ini::Ini;
use jid::Jid;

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

pub(crate) const DEFAULT_CONFIG: LazyCell<HashMap<&str, HashMap<&str, ConfigValue>>> =
    LazyCell::new(|| HashMap::new());

pub(crate) struct Config<'a> {
    filename: PathBuf,
    defaults: HashMap<&'a str, HashMap<&'a str, ConfigValue>>,
    default_section: &'a str,
    ini: Ini,
}

impl<'a> Config<'a> {
    /// Create a new Config object
    pub(crate) fn new<P: Into<PathBuf>>(
        filename: P,
        defaults: HashMap<&'a str, HashMap<&'a str, ConfigValue>>,
        default_section: Option<&'a str>,
    ) -> Result<Self, Error> {
        let filename: PathBuf = filename.into();
        let mut ini = Ini::new();
        ini.load(filename.clone())
            .map_err(|_| Error::UnableToOpenConfigFile(filename.clone()))?;

        Ok(Config {
            filename,
            defaults,
            default_section: default_section.unwrap_or("default"),
            ini: Ini::new(),
        })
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
        self.write(key.clone(), value.clone(), section.as_str())?;
        let _ = self.ini.set(section.as_str(), key, Some(value.to_string()));
        Ok(())
    }

    /// Write config file with the least modification to the original file, and replace the
    /// original.
    fn write(&self, key: &str, value: ConfigValue, _section: &str) -> Result<(), Error> {
        // Copy the file
        let tempfile = self.filename.clone().with_extension("tmp");
        fs::copy(self.filename.clone(), tempfile.clone())?;

        {
            // Parse the file, get seek offset
            let mut file = fs::File::open(tempfile.clone())?;
            let mut reader = BufReader::new(file);
            let mut line = String::new();
            let mut clear_offset: u64 = 0;

            let linestart = format!("{} ", key);
            loop {
                let len = reader.read_line(&mut line)?;
                if line.trim().starts_with(linestart.as_str()) {
                    // Found offset
                    break;
                }
                clear_offset = clear_offset + u64::try_from(len)?;  // This can fail?
            }

            // Keep remainder of the file in memory
            let mut remainder = String::new();
            reader.read_to_string(&mut remainder);

            let mut file = reader.into_inner();

            // Clear file after the found offset. If not offset was found, clears after EOF, and
            // the remainder is empty.
            file.set_len(clear_offset);
            file.write(format!("{} = {}\n", key, value).as_bytes());
            file.write(remainder.as_bytes());
        }

        fs::rename(tempfile, self.filename.clone());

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
