//! `validated_contract!`: a contract object whose stated invariants are checked on every
//! construction path (ARCHITECTURE.md §2, "멱등 키 등 명시된 불변식은 생성자 검증").
//!
//! `validated_contract!(#[attrs] Name, NameFields, check_fn);` declares `pub struct Name(NameFields)`
//! with:
//! - `TryFrom<NameFields>` as the only constructor (runs `check_fn(&NameFields)`);
//! - `Deserialize` through the same `TryFrom`, so ledger/Tape/inbox input is checked too;
//! - `Serialize` writing the fields unchanged (same wire form as `NameFields`);
//! - read-only field access through `Deref<Target = NameFields>` and `into_fields`.
macro_rules! validated_contract {
    ($(#[$meta:meta])* $name:ident, $fields:ty, $check:path) => {
        $(#[$meta])*
        pub struct $name($fields);

        impl ::core::convert::TryFrom<$fields> for $name {
            type Error = $crate::error::ContractError;

            fn try_from(fields: $fields) -> ::core::result::Result<Self, Self::Error> {
                $check(&fields)?;
                Ok(Self(fields))
            }
        }

        impl ::core::ops::Deref for $name {
            type Target = $fields;

            fn deref(&self) -> &$fields {
                &self.0
            }
        }

        impl $name {
            /// The checked fields, giving up the invariant guarantee.
            pub fn into_fields(self) -> $fields {
                self.0
            }
        }

        impl ::serde::Serialize for $name {
            fn serialize<S: ::serde::Serializer>(
                &self,
                serializer: S,
            ) -> ::core::result::Result<S::Ok, S::Error> {
                ::serde::Serialize::serialize(&self.0, serializer)
            }
        }

        impl<'de> ::serde::Deserialize<'de> for $name {
            fn deserialize<D: ::serde::Deserializer<'de>>(
                deserializer: D,
            ) -> ::core::result::Result<Self, D::Error> {
                let fields = <$fields as ::serde::Deserialize>::deserialize(deserializer)?;
                <Self as ::core::convert::TryFrom<$fields>>::try_from(fields)
                    .map_err(<D::Error as ::serde::de::Error>::custom)
            }
        }
    };
}
