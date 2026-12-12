# Catalog service context

The fictional acme-catalog service handles 2,000 reads and 20 updates per
second at api.example.test. Eight stateless API replicas share a remote cache.
Popular items are cached for 60 seconds. Expiration is synchronized after
deploys, and the primary datastore sees sharp read spikes at those boundaries.
Read p95 rises from 45 ms to 380 ms in those bursts.

Writers update the primary datastore and delete the corresponding cache key.
A concurrent read can still write an older version into the cache after that
deletion. The datastore exposes a monotonic version per item. The product
team accepts up to five seconds of staleness in steady state. Cache failure must
not take down the API. Incremental rollout can route traffic by replica or by
a stable hash of the item ID.
