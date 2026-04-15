use allocator_api2::alloc::Global;
use hashbrown::{DefaultHashBuilder, HashTable};
use std::hash::BuildHasher;

fn hash<T: std::hash::Hash>(builder: &DefaultHashBuilder, value: &T) -> u64 {
    builder.hash_one(value)
}

#[test]
fn construction_capacity_allocator_and_basic_queries_work_together() {
    let mut table: HashTable<i32> = HashTable::new();
    assert_eq!(table.len(), 0);
    assert!(table.is_empty());
    assert_eq!(table.capacity(), 0);
    assert_eq!(table.num_buckets(), 0);
    assert_eq!(table.allocation_size(), 0);

    let empty_cap: HashTable<i32> = HashTable::with_capacity(0);
    assert_eq!(empty_cap.len(), 0);
    assert_eq!(empty_cap.capacity(), 0);

    let reserved: HashTable<i32> = HashTable::with_capacity(10);
    assert_eq!(reserved.len(), 0);
    assert!(reserved.capacity() >= 10);

    let in_empty: HashTable<i32, Global> = HashTable::new_in(Global);
    assert_eq!(in_empty.len(), 0);
    assert_eq!(in_empty.capacity(), 0);

    let in_reserved: HashTable<i32, Global> = HashTable::with_capacity_in(5, Global);
    assert_eq!(in_reserved.len(), 0);
    assert!(in_reserved.capacity() >= 5);
    assert!(std::ptr::eq(in_reserved.allocator(), &Global));
}

#[test]
fn insert_lookup_mutation_and_bucket_access_paths_agree() {
    let builder = DefaultHashBuilder::default();
    let mut table = HashTable::new();

    for value in [10_i32, 20, 30] {
        let h = hash(&builder, &value);
        table.insert_unique(h, value, |v| hash(&builder, v));
    }

    assert_eq!(table.len(), 3);
    assert!(!table.is_empty());

    let h20 = hash(&builder, &20);
    assert_eq!(table.find(h20, |&v| v == 20), Some(&20));
    assert_eq!(table.find(hash(&builder, &99), |&v| v == 99), None);

    if let Some(v) = table.find_mut(h20, |&v| v == 20) {
        *v = 200;
    } else {
        panic!("expected value to be found");
    }
    assert_eq!(table.find(h20, |&v| v == 200), Some(&200));

    let index = table
        .find_bucket_index(h20, |&v| v == 200)
        .expect("bucket index should exist");
    assert_eq!(table.get_bucket(index), Some(&200));
    assert_eq!(table.get_bucket_mut(index).map(|v| *v), Some(200));

    assert!(table.get_bucket(table.num_buckets()).is_none());
    assert!(table.get_bucket_mut(table.num_buckets()).is_none());

    let occupied = table.get_bucket_entry(index).expect("occupied bucket");
    assert_eq!(*occupied.get(), 200);
    assert_eq!(occupied.remove().0, 200);

    assert_eq!(table.find(h20, |&v| v == 200), None);
    assert!(table.find_bucket_index(h20, |&v| v == 200).is_none());
}

#[test]
fn entry_reserve_shrink_clear_and_drain_work_together() {
    let builder = DefaultHashBuilder::default();
    let mut table = HashTable::new();

    table.reserve(8, |v| hash(&builder, v));
    let cap_after_reserve = table.capacity();
    assert!(cap_after_reserve >= 8);

    table
        .try_reserve(2, |v| hash(&builder, v))
        .expect("reserve should succeed");
    assert!(table.capacity() >= cap_after_reserve);

    for value in 0_i32..4 {
        let h = hash(&builder, &value);
        match table.entry(h, |&v| v == value, |v| hash(&builder, v)) {
            hashbrown::hash_table::Entry::Vacant(vacant) => {
                vacant.insert(value);
            }
            hashbrown::hash_table::Entry::Occupied(_) => panic!("expected vacant entry"),
        }
    }
    assert_eq!(table.len(), 4);

    match table.find_entry(hash(&builder, &1), |&v| v == 1) {
        Ok(entry) => {
            assert_eq!(*entry.get(), 1);
            assert_eq!(entry.remove().0, 1);
        }
        Err(_) => panic!("expected occupied entry"),
    }
    assert_eq!(table.find(hash(&builder, &1), |&v| v == 1), None);

    let removed: Vec<_> = table.extract_if(|v| *v % 2 == 0).collect();
    assert_eq!(removed.len(), 2);

    table.retain(|v| *v > 0);
    table.shrink_to_fit(|v| hash(&builder, v));
    assert!(table.capacity() >= table.len());

    let drained: Vec<_> = table.drain().collect();
    assert_eq!(table.len(), 0);
    assert!(table.is_empty());
    assert!(drained.iter().all(|v| *v > 0 || *v == 0));
}

#[test]
fn iterators_multi_lookup_and_bucket_scans_remain_consistent() {
    let builder = DefaultHashBuilder::default();
    let mut table = HashTable::new();

    for (k, v) in [("a", 1_i32), ("b", 2), ("c", 3), ("d", 4)] {
        table.insert_unique(hash(&builder, &k), (k, v), |entry| hash(&builder, &entry.0));
    }

    let mut bucket_count = 0;
    for index in table.iter_buckets() {
        assert!(table.get_bucket(index).is_some());
        bucket_count += 1;
    }
    assert_eq!(bucket_count, table.len());

    let a_hash = hash(&builder, &"a");
    let maybe = table.iter_hash(a_hash).collect::<Vec<_>>();
    assert!(!maybe.is_empty());
    assert!(maybe.iter().any(|(k, _)| *k == "a"));

    let mut_indices = table.iter_hash_buckets(a_hash).collect::<Vec<_>>();
    assert!(!mut_indices.is_empty());
    for index in mut_indices {
        assert!(table.get_bucket(index).is_some());
    }

    let [first, second] =
        table.get_disjoint_mut([hash(&builder, &"a"), hash(&builder, &"c")], |i, v| match i {
            0 => v.0 == "a",
            1 => v.0 == "c",
            _ => false,
        });
    assert_eq!(first.as_deref().map(|x| x.1), Some(1));
    assert_eq!(second.as_deref().map(|x| x.1), Some(3));

    if let Some((_, value)) = first {
        *value += 10;
    }
    if let Some((_, value)) = second {
        *value += 20;
    }

    assert_eq!(table.find(a_hash, |v| v.0 == "a").map(|v| v.1), Some(11));
    assert_eq!(
        table.find(hash(&builder, &"c"), |v| v.0 == "c").map(|v| v.1),
        Some(23)
    );

    let many = table.get_many_mut([hash(&builder, &"a"), hash(&builder, &"missing")], |i, v| match i {
        0 => v.0 == "a",
        1 => v.0 == "missing",
        _ => false,
    });
    assert_eq!(many[0].as_deref().map(|x| x.1), Some(11));
    assert!(many[1].is_none());
}

#[test]
fn unchecked_bucket_and_disjoint_access_roundtrip_safely_for_valid_indices() {
    let builder = DefaultHashBuilder::default();
    let mut table = HashTable::new();

    for n in 1_i32..=3 {
        table.insert_unique(hash(&builder, &n), n, |v| hash(&builder, v));
    }

    let idx = table
        .find_bucket_index(hash(&builder, &2), |&v| v == 2)
        .expect("expected bucket index");
    let safe_ref = table.get_bucket(idx).expect("occupied bucket");
    let unsafe_ref = unsafe { table.get_bucket_unchecked(idx) };
    assert!(std::ptr::eq(safe_ref, unsafe_ref));

    let safe_mut_ptr = table
        .get_bucket_mut(idx)
        .expect("occupied mutable bucket") as *mut i32;
    let unsafe_mut_ptr = unsafe { table.get_bucket_unchecked_mut(idx) as *mut i32 };
    assert_eq!(safe_mut_ptr, unsafe_mut_ptr);

    let safe_entry_ptr = table
        .get_bucket_entry(idx)
        .expect("occupied entry")
        .into_mut() as *mut i32;
    let unsafe_entry_ptr = unsafe { table.get_bucket_entry_unchecked(idx).into_mut() as *mut i32 };
    assert_eq!(safe_entry_ptr, unsafe_entry_ptr);

    let disjoint = unsafe {
        table.get_disjoint_unchecked_mut([hash(&builder, &1), hash(&builder, &3)], |i, v| match i {
            0 => v == &1,
            1 => v == &3,
            _ => false,
        })
    };
    assert_eq!(disjoint[0].as_deref().copied(), Some(1));
    assert_eq!(disjoint[1].as_deref().copied(), Some(3));
}