package ingest

import (
	"context"
	"encoding/json"
	"os"
	"sync"
	"time"

	"github.com/redis/go-redis/v9"
	"github.com/twmb/franz-go/pkg/kgo"
)

// RedisDedup keeps event ids for 30 days, longer than any processor retries.
type RedisDedup struct{ R redis.UniversalClient }

func (d RedisDedup) First(ctx context.Context, key string) (bool, error) {
	return d.R.SetNX(ctx, "wh:seen:"+key, 1, 30*24*time.Hour).Result()
}

func (d RedisDedup) Forget(ctx context.Context, key string) error {
	return d.R.Del(ctx, "wh:seen:"+key).Err()
}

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
