variable "name" {
  type = string
}

variable "services" {
  type = list(string)
}

variable "recovery_window_in_days" {
  type    = number
  default = 7
}
