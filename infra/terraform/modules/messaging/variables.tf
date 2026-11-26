variable "name" {
  type = string
}

variable "topics" {
  type    = list(string)
  default = ["order-events", "stock-events"]
}

variable "queues" {
  description = "Consumer queue name -> source topic and event types it receives"
  type = map(object({
    topic       = string
    event_types = list(string)
  }))
  default = {
    "catalog-order-events" = {
      topic       = "order-events"
      event_types = ["OrderCreated"]
    }
    "orders-stock-events" = {
      topic       = "stock-events"
      event_types = ["StockReserved", "StockRejected"]
    }
    "notifications-order-events" = {
      topic       = "order-events"
      event_types = ["OrderStatusChanged"]
    }
  }
}

variable "max_receive_count" {
  description = "Deliveries before a message is moved to the DLQ"
  type        = number
  default     = 5
}
