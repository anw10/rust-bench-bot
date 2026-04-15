use hashbrown::DefaultHashBuilder;
use std::any::Any;
use std::borrow::{Borrow, BorrowMut};
use std::convert::{TryFrom, TryInto};
use std::fmt::Debug;
use std::hash::{BuildHasher, Hash, Hasher};

#[test]
fn default_hash_builder_build_hasher_and_hash_one_agree() {
    let builder = DefaultHashBuilder::default();

    let mut hasher = builder.build_hasher();
    123u64.hash(&mut hasher);
    let manual = hasher.finish();

    let via_hash_one = builder.hash_one(123u64);
    assert_eq!(manual, via_hash_one);

    let mut hasher_str = builder.build_hasher();
    "hashbrown".hash(&mut hasher_str);
    let manual_str = hasher_str.finish();

    let via_hash_one_str = builder.hash_one("hashbrown");
    assert_eq!(manual_str, via_hash_one_str);
}

#[test]
fn default_hash_builder_clone_from_and_debug_formatting() {
    let source = DefaultHashBuilder::default();
    let mut target = DefaultHashBuilder::default();

    target.clone_from(&source);

    let mut h1 = source.build_hasher();
    let mut h2 = target.build_hasher();
    "clone_from".hash(&mut h1);
    "clone_from".hash(&mut h2);

    assert_eq!(h1.finish(), h2.finish());

    let debug_text = format!("{:?}", source);
    assert!(!debug_text.is_empty());

    fn assert_debug<T: Debug>(_: &T) {}
    assert_debug(&source);
}

#[test]
fn default_hash_builder_type_id_and_borrow_roundtrip() {
    let mut builder = DefaultHashBuilder::default();

    let type_id_from_any = (&builder as &dyn Any).type_id();
    assert_eq!(type_id_from_any, DefaultHashBuilder::default().type_id());

    let borrowed: &DefaultHashBuilder = builder.borrow();
    let mut hasher = borrowed.build_hasher();
    999usize.hash(&mut hasher);
    let hash_before = hasher.finish();

    let borrowed_mut: &mut DefaultHashBuilder = builder.borrow_mut();
    let mut hasher_after = borrowed_mut.build_hasher();
    999usize.hash(&mut hasher_after);
    let hash_after = hasher_after.finish();

    assert_eq!(hash_before, hash_after);
}

#[test]
fn default_hash_builder_from_into_to_owned_and_clone_into() {
    let builder = DefaultHashBuilder::default();

    let from_builder: DefaultHashBuilder = DefaultHashBuilder::from(builder);
    let owned_builder: DefaultHashBuilder = from_builder.to_owned();

    let mut clone_target = DefaultHashBuilder::default();
    owned_builder.clone_into(&mut clone_target);

    let into_builder: DefaultHashBuilder = owned_builder.into();
    let try_from_builder = DefaultHashBuilder::try_from(into_builder).expect("TryFrom<Self> should succeed");
    let try_into_builder: DefaultHashBuilder = try_from_builder
        .try_into()
        .expect("TryInto<Self> should succeed");

    let mut h1 = try_into_builder.build_hasher();
    let mut h2 = clone_target.build_hasher();
    "identity".hash(&mut h1);
    "identity".hash(&mut h2);

    assert_eq!(h1.finish(), h2.finish());
}

#[test]
fn default_hash_builder_multi_step_usage_with_results_and_options() {
    let base = DefaultHashBuilder::default();

    let candidate: Result<DefaultHashBuilder, _> = DefaultHashBuilder::try_from(base);
    let mut builder = candidate.expect("infallible conversion should succeed");

    let maybe_borrowed = Some(builder.borrow());
    let borrowed = maybe_borrowed.expect("builder should be present");

    let mut hasher = borrowed.build_hasher();
    "pipeline".hash(&mut hasher);
    let first_hash = hasher.finish();

    let cloned = borrowed.to_owned();
    let hash_from_cloned = cloned.hash_one("pipeline");
    assert_eq!(first_hash, hash_from_cloned);

    let mut updated = DefaultHashBuilder::default();
    updated.clone_from(&cloned);

    let mut hasher_updated = updated.build_hasher();
    "pipeline".hash(&mut hasher_updated);
    assert_eq!(first_hash, hasher_updated.finish());

    let borrowed_mut = builder.borrow_mut();
    let _ = borrowed_mut.build_hasher().finish();

    let debug_repr = format!("{:?}", updated);
    assert!(!debug_repr.is_empty());
}