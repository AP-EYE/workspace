"""Generate synthetic fixture/token manifest inside disposable official image."""
import json
from pathlib import Path
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token

# Reuse audited fixture builders; do not execute their force_authenticate probes.
nutrition={}; lists={}
exec(Path('/tmp/nutrition.py').read_text().split('rows = []')[0], nutrition)
exec(Path('/tmp/list.py').read_text().split('rows = []')[0], lists)
# Optional nutrition fields must have values for direct mealitem computation.
# This alters fixture data only, not application code.
nutrition['Ingredient'].objects.filter(name__contains='synthetic food').update(carbohydrates_sugar=1, fat_saturated=1, fiber=1, sodium=1)
charlie=User.objects.create(username='apeye_unrelated')
def credentials(users):
    return {name: Token.objects.get_or_create(user=user)[0].key for name,user in dict(users,charlie=charlie).items()}
targets={}
for owner,plan in nutrition['plans'].items():
    meal=plan.meal_set.first()
    item=meal.mealitem_set.first()
    targets[owner]={'nutritionplan':plan.pk,'meal':meal.pk,'mealitem':item.pk,'energy':111 if owner=='alice' else 222}
manifest={'nutrition_tokens':credentials(nutrition['users']),'list_tokens':credentials(lists['users']),'targets':targets,'list_gold':lists['gold']}
Path('/tmp/fixture.json').write_text(json.dumps(manifest))
print('fixture ready; tokens confined to disposable container and runner memory')
