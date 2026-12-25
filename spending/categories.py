from django.db.models import TextChoices


class Category(TextChoices):
    EQUIPMENT = "equipment", "Equipment"
    SOFTWARE = "software", "Software"
    SERVICES = "services", "Services"
    VENUE = "venue", "Venue and catering"
    PRINT = "print", "Print and materials"
    TRAINING = "training", "Training"
    OTHER = "other", "Something else"
