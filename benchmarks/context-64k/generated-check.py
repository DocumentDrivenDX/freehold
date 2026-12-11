class LRUCache:
    def __init__(self, capacity: int):
        self.capacity = capacity
        self.cache = {}

    def get(self, key: int) -> int:
        if key not in self.cache:
            return -1
        # Move to end to mark as recently used
        self.cache[key] = self.cache.pop(key)
        return self.cache[key]

    def put(self, key: int, value: int) -> None:
        if self.capacity <= 0:
            return
        if key in self.cache:
            # Remove existing key to update its position
            self.cache.pop(key)
        elif len(self.cache) >= self.capacity:
            # Evict least recently used (first item in dict)
            self.cache.pop(next(iter(self.cache)))
        # Insert new key-value pair at the end
        self.cache[key] = value


c=LRUCache(2)
c.put(1,1);c.put(2,2);assert c.get(1)==1
c.put(3,3);assert c.get(2)==-1
c.put(1,10);c.put(4,4);assert c.get(3)==-1;assert c.get(1)==10;assert c.get(4)==4
c=LRUCache(0);c.put('x',3);assert c.get('x')==-1
c=LRUCache(1);c.put('x',1);c.put('x',2);assert c.get('x')==2
c.put('y',3);assert c.get('x')==-1;assert c.get('y')==3
print('All LRU checks passed')
