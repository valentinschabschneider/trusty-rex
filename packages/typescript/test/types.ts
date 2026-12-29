// Only type checked, against the built package.
import { TrustyRex, type State } from '@valentin.schabschneider/trusty-rex';

interface Car {
    name: string;
    wheels: { size: number }[];
}

const cars = new TrustyRex({ url: 'http://localhost:8000' }).logbook<Car>('car');

cars.send('1', { name: 'Rex', wheels: [] });
// @ts-expect-error a property is missing
cars.send('1', { name: 'Rex' });

export const saved: Promise<State<Car>> = cars.save('1', { name: 'Rex', wheels: [] });
export const size = cars.history('1').then((states) => states[0]!.data.wheels[0]!.size);

cars.migrate(({ title, ...rest }) => ({ ...rest, name: title }));
// @ts-expect-error not the type of the logbook
cars.migrate(() => ({ name: 1 }));
