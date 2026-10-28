# Runs inside the container via `manage.py shell`. Users + tokens + unowned catalog objects.
import json
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token
from wger.core.models import Language, License
from wger.nutrition.models import Ingredient
from wger.exercises.models import Exercise, ExerciseCategory

# Empty DB after migrate: profile/ingredient defaults point at language 1/2 and license 2.
Language.objects.get_or_create(id=1, defaults={'short_name': 'en', 'full_name': 'English', 'full_name_en': 'English'})
Language.objects.get_or_create(id=2, defaults={'short_name': 'de', 'full_name': 'Deutsch', 'full_name_en': 'German'})
License.objects.get_or_create(id=2, defaults={'full_name': 'Synthetic fixture license', 'short_name': 'synthetic'})
tokens = {}
for name in ('alice', 'bob', 'charlie'):
    u, _ = User.objects.get_or_create(username=name)
    tokens[name] = Token.objects.get_or_create(user=u)[0].key

lang = Language.objects.first()
lic = License.objects.first()
ing = Ingredient.objects.create(
    name='l2 synthetic food', language=lang, license=lic, energy=100, protein=10,
    carbohydrates=10, carbohydrates_sugar=1, fat=5, fat_saturated=1, fiber=1, sodium=1,
)
cat = ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='l2cat')
ex = Exercise.objects.create(category=cat, license=lic)
json.dump({'tokens': tokens, 'ingredient': ing.pk, 'exercise': ex.pk}, open('/tmp/l2setup.json', 'w'))
print('setup ok', 'ingredient', ing.pk, 'exercise', ex.pk, 'lang', lang and lang.pk, 'license', lic and lic.pk)
