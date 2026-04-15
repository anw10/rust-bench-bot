use hashbrown::{DefaultHashBuilder, HashMap};
use std::collections::hash_map::DefaultHasher;
use std::hash::{BuildHasher, Hash, Hasher};

fn compute_hash<K: Hash + ?Sized, S: BuildHasher>(hash_builder: &S, key: &K) -> u64 {
    let mut state = hash_builder.build_hasher();
    key.hash(&mut state);
    state.finish()
}

#[test]
fn construction_capacity_and_basic_queries_work_together() {
    let empty: HashMap<&str, i32> = HashMap::new();
    assert_eq!(empty.len(), 0);
    assert!(empty.is_empty());
    assert_eq!(empty.capacity(), 0);

    let mut reserved: HashMap<&str, i32> = HashMap::with_capacity(8);
    assert_eq!(reserved.len(), 0);
    assert!(reserved.capacity() >= 8);

    reserved.insert("alpha", 1);
    reserved.insert("beta", 2);
    assert_eq!(reserved.len(), 2);
    assert!(!reserved.is_empty());
    assert_eq!(reserved.get(&"alpha"), Some(&1));
    assert_eq!(reserved.get_key_value(&"beta"), Some((&"beta", &2)));

    let cap_before_clear = reserved.capacity();
    reserved.clear();
    assert!(reserved.is_empty());
    assert_eq!(reserved.len(), 0);
    assert_eq!(reserved.capacity(), cap_before_clear);

    let hasher = DefaultHashBuilder::default();
    let map: HashMap<i32, i32> = HashMap::with_hasher(hasher);
    assert_eq!(map.len(), 0);
    assert_eq!(map.capacity(), 0);

    let map2: HashMap<i32, i32> =
        HashMap::with_capacity_and_hasher(4, DefaultHashBuilder::default());
    assert_eq!(map2.len(), 0);
    assert!(map2.capacity() >= 4);
}

#[test]
fn reserve_try_reserve_shrink_and_drain_preserve_expected_state() {
    let mut map: HashMap<i32, i32> = HashMap::new();
    assert_eq!(map.capacity(), 0);

    map.reserve(10);
    assert!(map.capacity() >= 10);

    map.try_reserve(5).expect("reserve should succeed");
    let cap_after_reserve = map.capacity();
    assert!(cap_after_reserve >= 10);

    for i in 0..6 {
        map.insert(i, i * 10);
    }
    assert_eq!(map.len(), 6);
    assert!(map.capacity() >= cap_after_reserve);

    let cap_before_drain = map.capacity();
    let drained: Vec<_> = map.drain().collect();
    assert_eq!(map.len(), 0);
    assert!(map.is_empty());
    assert_eq!(map.capacity(), cap_before_drain);
    assert_eq!(drained.len(), 6);

    map.extend((0..3).map(|i| (i, i + 1)));
    assert_eq!(map.len(), 3);
    map.shrink_to_fit();
    assert!(map.capacity() >= 3);

    let mut map2: HashMap<i32, i32> = HashMap::with_capacity(50);
    map2.insert(1, 10);
    map2.insert(2, 20);
    map2.shrink_to_fit();
    assert!(map2.capacity() >= 2);
    assert_eq!(map2.len(), 2);
}

#[test]
fn retain_extract_if_and_consuming_iterators_interoperate() {
    let mut map: HashMap<i32, i32> = (0..8).map(|x| (x, x * 10)).collect();
    assert_eq!(map.len(), 8);

    map.retain(|&k, v| {
        *v += 1;
        k % 2 == 0
    });

    assert_eq!(map.len(), 4);
    for k in [0, 2, 4, 6] {
        assert_eq!(map.get(&k), Some(&(k * 10 + 1)));
    }

    let extracted: HashMap<i32, i32> = map.extract_if(|&k, v| {
        *v += 100;
        k >= 4
    })
    .collect();

    assert_eq!(map.len(), 2);
    assert_eq!(map.get(&0), Some(&1));
    assert_eq!(map.get(&2), Some(&21));
    assert_eq!(extracted.len(), 2);
    assert_eq!(extracted.get(&4), Some(&141));
    assert_eq!(extracted.get(&6), Some(&161));

    let mut keys: Vec<_> = extracted.clone().into_keys().collect();
    keys.sort_unstable();
    assert_eq!(keys, vec![4, 6]);

    let mut values: Vec<_> = extracted.into_values().collect();
    values.sort_unstable();
    assert_eq!(values, vec![141, 161]);

    let mut drained = map.clone().into_iter().collect::<Vec<_>>();
    drained.sort_unstable();
    assert_eq!(drained, vec![(0, 1), (2, 21)]);
}

#[test]
fn entry_entry_ref_try_insert_and_remove_entry_cover_update_paths() {
    let mut map: HashMap<String, usize> = HashMap::new();

    for word in ["poneyland", "horseyland", "poneyland", "poneyland"] {
        *map.entry_ref(word).or_insert(0) += 1;
    }
    assert_eq!(map["poneyland"], 3);
    assert_eq!(map["horseyland"], 1);

    let v = map.entry("dragonland".to_string()).or_insert(10);
    *v += 5;
    assert_eq!(map.get(&"dragonland".to_string()), Some(&15));

    let got = map.try_insert("dragonland".to_string(), 99);
    match got {
        Err(err) => {
            assert_eq!(err.entry.key(), &"dragonland".to_string());
            assert_eq!(err.entry.get(), &15);
            assert_eq!(err.value, 99);
        }
        Ok(_) => panic!("expected occupied error"),
    }

    let inserted = map
        .try_insert("newland".to_string(), 7)
        .expect("insertion should succeed");
    assert_eq!(*inserted, 7);
    *inserted = 8;
    assert_eq!(map.get(&"newland".to_string()), Some(&8));

    assert_eq!(
        map.remove_entry(&"newland".to_string()),
        Some(("newland".to_string(), 8))
    );
    assert_eq!(map.remove_entry(&"missing".to_string()), None);
}

#[test]
fn mutable_multi_lookup_apis_behave_consistently() {
    let mut map: HashMap<String, i32> = [
        ("Bodleian Library".to_string(), 1602),
        ("Athenæum".to_string(), 1807),
        ("Herzogin-Anna-Amalia-Bibliothek".to_string(), 1691),
        ("Library of Congress".to_string(), 1800),
    ]
    .into_iter()
    .collect();

    let [Some(a), Some(b)] = map.get_disjoint_mut(["Athenæum", "Bodleian Library"]) else {
        panic!("expected both entries")
    };
    *a += 1;
    *b += 2;

    let got = map.get_disjoint_mut(["Athenæum", "Library of Congress", "missing"]);
    assert!(got[2].is_none());
    assert_eq!(got[0].as_deref().copied(), Some(1808));
    assert_eq!(got[1].as_deref().copied(), Some(1800));

    let got_kv = map.get_disjoint_key_value_mut(["Bodleian Library", "Gewandhaus"]);
    assert!(got_kv[1].is_none());
    assert_eq!(
        got_kv[0].as_ref().map(|(k, v)| (k.as_str(), **v)),
        Some(("Bodleian Library", 1604))
    );

    let got_kv_many = map.get_disjoint_key_value_mut(["Athenæum", "Herzogin-Anna-Amalia-Bibliothek"]);
    assert_eq!(
        got_kv_many[0].as_ref().map(|(k, v)| (k.as_str(), **v)),
        Some(("Athenæum", 1808))
    );
    assert_eq!(
        got_kv_many[1].as_ref().map(|(k, v)| (k.as_str(), **v)),
        Some(("Herzogin-Anna-Amalia-Bibliothek", 1691))
    );

    let unsafe_got = unsafe { map.get_disjoint_unchecked_mut(["Athenæum", "Library of Congress"]) };
    assert_eq!(unsafe_got[0].as_deref().copied(), Some(1808));
    assert_eq!(unsafe_got[1].as_deref().copied(), Some(1800));

    let unsafe_kv = unsafe {
        map.get_disjoint_key_value_unchecked_mut(["Athenæum", "Library of Congress"])
    };
    assert_eq!(
        unsafe_kv[0].as_ref().map(|(k, v)| (k.as_str(), **v)),
        Some(("Athenæum", 1808))
    );
    assert_eq!(
        unsafe_kv[1].as_ref().map(|(k, v)| (k.as_str(), **v)),
        Some(("Library of Congress", 1800))
    );

    let unsafe_many = unsafe { map.get_disjoint_unchecked_mut(["Athenæum", "missing"]) };
    assert_eq!(unsafe_many[0].as_deref().copied(), Some(1808));
    assert!(unsafe_many[1].is_none());

    let unsafe_many_kv = unsafe {
        map.get_disjoint_key_value_unchecked_mut(["Bodleian Library", "Herzogin-Anna-Amalia-Bibliothek"])
    };
    assert_eq!(
        unsafe_many_kv[0].as_ref().map(|(k, v)| (k.as_str(), **v)),
        Some(("Bodleian Library", 1604))
    );
    assert_eq!(
        unsafe_many_kv[1].as_ref().map(|(k, v)| (k.as_str(), **v)),
        Some(("Herzogin-Anna-Amalia-Bibliothek", 1691))
    );
}

#[test]
fn raw_entry_and_insert_unique_unchecked_roundtrip() {
    let mut map = HashMap::new();
    map.extend([("a", 100), ("b", 200), ("c", 300)]);

    match map.raw_entry_mut().from_key(&"a") {
        hashbrown::hash_map::RawEntryMut::Occupied(mut view) => {
            assert_eq!(view.get(), &100);
            assert_eq!(view.insert(1111), 100);
        }
        hashbrown::hash_map::RawEntryMut::Vacant(_) => panic!("expected occupied"),
    }
    assert_eq!(map[&"a"], 1111);

    let hash = compute_hash(map.hasher(), &"c");
    match map.raw_entry_mut().from_key_hashed_nocheck(hash, &"c") {
        hashbrown::hash_map::RawEntryMut::Occupied(view) => {
            assert_eq!(view.remove_entry(), ("c", 300));
        }
        hashbrown::hash_map::RawEntryMut::Vacant(_) => panic!("expected occupied"),
    }
    assert_eq!(map.get(&"c"), None);

    let key = "d";
    let hash = compute_hash(map.hasher(), &key);
    match map.raw_entry_mut().from_hash(hash, |q| *q == key) {
        hashbrown::hash_map::RawEntryMut::Vacant(view) => {
            let (k, value) = view.insert("d", 4000);
            assert_eq!((*k, *value), ("d", 4000));
            *value = 40000;
        }
        hashbrown::hash_map::RawEntryMut::Occupied(_) => panic!("expected vacant"),
    }
    assert_eq!(map[&"d"], 40000);

    let mut copied = HashMap::new();
    for (k, v) in map.clone().into_iter() {
        unsafe {
            copied.insert_unique_unchecked(k, v);
        }
    }
    assert_eq!(copied, map);
}

#[test]
fn conversion_clone_and_formatting_behave_sensibly() {
    let map1 = HashMap::from([(1, 2), (3, 4)]);
    let map2: HashMap<_, _> = [(1, 2), (3, 4)].into();
    assert_eq!(map1, map2);

    let mut cloned = HashMap::new();
    cloned.clone_from(&map1);
    assert_eq!(cloned, map1);

    let text = format!("{:?}", cloned);
    assert!(!text.is_empty());

    let via_iter = [(10, 20), (30, 40)].into_iter().collect::<HashMap<_, _>>();
    assert_eq!(via_iter.get_key_value(&10), Some((&10, &20)));

    let mut into_keys = via_iter.clone().into_keys().collect::<Vec<_>>();
    let mut into_values = via_iter.into_values().collect::<Vec<_>>();
    into_keys.sort_unstable();
    into_values.sort_unstable();
    assert_eq!(into_keys, vec![10, 30]);
    assert_eq!(into_values, vec![20, 40]);
}

#[test]
fn default_hasher_clone_and_hashmap_hasher_ref_are_consistent() {
    let mut h1 = DefaultHasher::default();
    let mut h2 = h1.clone();
    123u32.hash(&mut h1);
    123u32.hash(&mut h2);
    assert_eq!(h1.finish(), h2.finish());

    let map: HashMap<i32, i32> = HashMap::with_hasher(DefaultHashBuilder::default());
    let builder = map.hasher();
    let hash_a = compute_hash(builder, &"alpha");
    let hash_b = compute_hash(builder, &"alpha");
    assert_eq!(hash_a, hash_b);
}