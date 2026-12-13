from locust import HttpUser, between, constant, task


class SteadyUser(HttpUser):
    """Calm background traffic: each user places one order every 1 to 3 seconds."""

    wait_time = between(1, 3)

    @task
    def create_order(self):
        self.client.post("/order", name="POST /order")


class BurstUser(HttpUser):
    """Heavy traffic: each user sends the next order the moment the last one returns."""

    wait_time = constant(0)

    @task
    def create_order(self):
        self.client.post("/order", name="POST /order")
