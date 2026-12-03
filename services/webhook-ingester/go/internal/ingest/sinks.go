package ingest

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"sync"
	"time"

	"github.com/redis/go-redis/v9"
	"github.com/twmb/franz-go/pkg/kgo"
)

// RedisDedup holds a claim for two minutes and keeps published ids for 30 days, longer than any
// processor retries.
type RedisDedup struct{ R redis.UniversalClient }

const (
	pendingTTL = 2 * time.Minute
	doneTTL    = 30 * 24 * time.Hour
)

func (d RedisDedup) Claim(ctx context.Context, key string) (Claim, error) {
	ok, err := d.R.SetNX(ctx, "wh:seen:"+key, "pending", pendingTTL).Result()
	if err != nil || ok {
		return ClaimNew, err
	}
	v, err := d.R.Get(ctx, "wh:seen:"+key).Result()
	if errors.Is(err, redis.Nil) {
		return ClaimPending, nil // expired between the two calls; let the retry claim it
	}
	if err != nil {
		return ClaimNew, err
	}
	if v == "done" {
		return ClaimDone, nil
	}
	return ClaimPending, nil
}

func (d RedisDedup) Confirm(ctx context.Context, key string) error {
	return d.R.Set(ctx, "wh:seen:"+key, "done", doneTTL).Err()
}

func (d RedisDedup) Forget(ctx context.Context, key string) error {
	return d.R.Del(ctx, "wh:seen:"+key).Err()
}

// Ping checks Redis, for readiness.
func (d RedisDedup) Ping(ctx context.Context) error { return d.R.Ping(ctx).Err() }

// KafkaPublisher produces to one topic and waits for the brokers' acknowledgement.
type KafkaPublisher struct {
	Client *kgo.Client
	Topic  string
}

func (k KafkaPublisher) Publish(ctx context.Context, key string, value []byte) error {
	return k.Client.ProduceSync(ctx, &kgo.Record{Topic: k.Topic, Key: []byte(key), Value: value}).FirstErr()
}

// FilePublisher appends JSON lines; it is the local-run stand-in for Kafka.
type FilePublisher struct {
	mu   sync.Mutex
	Path string
}

func (f *FilePublisher) Publish(_ context.Context, key string, value []byte) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	fh, err := os.OpenFile(f.Path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	defer fh.Close()
	line, _ := json.Marshal(map[string]any{"key": key, "value": json.RawMessage(value)})
	_, err = fh.Write(append(line, '\n'))
	return err
}
