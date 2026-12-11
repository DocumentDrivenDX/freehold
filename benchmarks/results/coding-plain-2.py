from collections import OrderedDict
import unittest


class LRUCache:
    """Fixed-capacity LRU cache backed by an OrderedDict.

    Keys are ordered from least recently used (front) to most recently
    used (back). Eviction removes the front entry.
    """

    def __init__(self, capacity):
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity <= 0:
            raise ValueError("capacity must be a positive integer")
        self._capacity = capacity
        self._data = OrderedDict()

    def get(self, key, default=None):
        if key in self._data:
            self._data.move_to_end(key)
            return self._data[key]
        return default

    def put(self, key, value):
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = value
        if len(self._data) > self._capacity:
            self._data.popitem(last=False)

    def __len__(self):
        return len(self._data)

    def __contains__(self, key):
        return key in self._data


class LRUCacheTests(unittest.TestCase):
    def test_eviction(self):
        cache = LRUCache(2)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.put("c", 3)  # evicts "a" (least recently used)
        self.assertEqual(len(cache), 2)
        self.assertNotIn("a", cache)
        self.assertEqual(cache.get("b"), 2)
        self.assertEqual(cache.get("c"), 3)

    def test_get_updates_recency(self):
        cache = LRUCache(2)
        cache.put("a", 1)
        cache.put("b", 2)
        self.assertEqual(cache.get("a"), 1)  # "a" becomes most recent
        cache.put("c", 3)  # evicts "b", not "a"
        self.assertNotIn("b", cache)
        self.assertEqual(cache.get("a"), 1)

    def test_update_existing_key_no_eviction(self):
        cache = LRUCache(2)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.put("a", 10)  # update, must not evict "b"
        self.assertEqual(len(cache), 2)
        self.assertEqual(cache.get("b"), 2)
        self.assertEqual(cache.get("a"), 10)

    def test_missing_key_returns_default(self):
        cache = LRUCache(2)
        self.assertEqual(cache.get("missing"), None)
        self.assertEqual(cache.get("missing", "fallback"), "fallback")

    def test_stored_none_value(self):
        cache = LRUCache(2)
        cache.put("k", None)
        self.assertIn("k", cache)
        self.assertIsNone(cache.get("k"))
        self.assertEqual(cache.get("k", "default"), None)  # key exists, default not used

    def test_membership_does_not_change_recency(self):
        cache = LRUCache(2)
        cache.put("a", 1)
        cache.put("b", 2)
        self.assertIn("a", cache)  # membership check must not touch recency
        cache.put("c", 3)  # "a" is still least recently used, gets evicted
        self.assertNotIn("a", cache)
        self.assertEqual(cache.get("c"), 3)
        self.assertEqual(cache.get("b"), 2)

    def test_invalid_capacity(self):
        for bad in (0, -1, -5):
            with self.assertRaises(ValueError):
                LRUCache(bad)


if __name__ == "__main__":
    unittest.main()
